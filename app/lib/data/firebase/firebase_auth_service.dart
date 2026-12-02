/// [AuthService] backed by Firebase Auth. Messages never reveal whether an
/// email has an account.
library;

import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart' show FirebaseAuthException;
import 'package:flutter/foundation.dart';

import '../auth_service.dart';
import 'auth_backend.dart';
import 'push_registrar.dart';

/// Maps a Firebase error code to our short stable codes. Unknown-account and
/// wrong-password collapse into one code on purpose.
String mapFirebaseAuthCode(String code) => switch (code) {
  'invalid-email' => 'invalid-email',
  'user-not-found' ||
  'wrong-password' ||
  'invalid-credential' ||
  'invalid-login-credentials' ||
  'invalid-verification-code' => 'invalid-credential',
  'weak-password' => 'weak-password',
  'too-many-requests' || 'quota-exceeded' => 'too-many-requests',
  'network-request-failed' => 'network',
  'user-disabled' => 'user-disabled',
  'popup-closed-by-user' || 'cancelled' || 'canceled' => 'cancelled',
  _ => 'unknown',
};

class FirebaseAuthService implements AuthService {
  FirebaseAuthService({
    required AuthBackend backend,
    required GoogleIdTokenSource google,
    PushRegistrar? push,
  }) : _backend = backend,
       _google = google,
       _push = push {
    _lastUid = _backend.currentUser?.uid;
    _sub = _backend.userChanges.listen(_onUser, onError: (_) {});
    if (_lastUid != null) _registerPush();
  }

  final AuthBackend _backend;
  final GoogleIdTokenSource _google;
  final PushRegistrar? _push;
  StreamSubscription<AuthUser?>? _sub;
  String? _lastUid;

  void _onUser(AuthUser? u) {
    if (u?.uid == _lastUid) return;
    _lastUid = u?.uid;
    if (u != null) _registerPush();
  }

  void _registerPush() {
    final p = _push;
    if (p != null) unawaited(p.registerIfPermitted());
  }

  void dispose() => _sub?.cancel();

  @override
  bool get requiresSignIn => true;

  @override
  AuthUser? get current => _backend.currentUser;

  @override
  Stream<AuthUser?> get user async* {
    yield current;
    yield* _backend.userChanges;
  }

  Future<T> _guard<T>(
    Future<T> Function() body, {
    bool register = false,
  }) async {
    try {
      return await body();
    } on AuthException {
      rethrow;
    } on FirebaseAuthException catch (e) {
      // Registering with a used email must not confirm the account exists.
      final code = register && e.code == 'email-already-in-use'
          ? 'unknown'
          : mapFirebaseAuthCode(e.code);
      throw AuthException(code);
    } catch (e) {
      debugPrint('Auth error: $e');
      throw const AuthException('unknown');
    }
  }

  @override
  Future<void> signInEmail(String email, String password) =>
      _guard(() => _backend.signInWithEmail(email.trim(), password));

  @override
  Future<void> registerEmail(String email, String password) => _guard(
    () => _backend.createWithEmail(email.trim(), password),
    register: true,
  );

  @override
  Future<void> sendReset(String email) async {
    try {
      await _guard(() => _backend.sendPasswordReset(email.trim()));
    } on AuthException catch (e) {
      // Same outcome whether or not the account exists.
      if (e.code != 'invalid-credential') rethrow;
    }
  }

  @override
  Future<void> signInGoogle() => _guard(() async {
    final idToken = await _google.signIn();
    if (idToken == null || idToken.isEmpty)
      throw const AuthException('cancelled');
    await _backend.signInWithGoogleIdToken(idToken);
  });

  @override
  Future<void> signOut() async {
    // Needs the still-valid session, so before signing out. Never blocks.
    final p = _push;
    if (p != null) {
      try {
        await p.unregister();
      } catch (e) {
        debugPrint('Push unregister failed: $e');
      }
    }
    try {
      await _google.signOut();
    } catch (e) {
      debugPrint('Google sign-out failed: $e');
    }
    await _guard(_backend.signOut);
  }
}
