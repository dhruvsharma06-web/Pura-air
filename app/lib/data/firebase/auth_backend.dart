/// Thin seam over firebase_auth and google_sign_in so the service and token
/// provider can be tested with fakes.
library;

import 'package:firebase_auth/firebase_auth.dart';
import 'package:google_sign_in/google_sign_in.dart';

import '../auth_service.dart';

abstract interface class AuthBackend {
  AuthUser? get currentUser;
  Stream<AuthUser?> get userChanges;
  Future<void> signInWithEmail(String email, String password);
  Future<void> createWithEmail(String email, String password);
  Future<void> sendPasswordReset(String email);
  Future<void> signInWithGoogleIdToken(String idToken);
  Future<void> signOut();
  Future<String?> idToken({bool forceRefresh = false});
}

/// Returns a Google ID token, or null if the user backed out.
abstract interface class GoogleIdTokenSource {
  Future<String?> signIn();
  Future<void> signOut();
}

AuthUser? _toUser(User? u) => u == null
    ? null
    : AuthUser(uid: u.uid, email: u.email, displayName: u.displayName);

class FirebaseAuthBackend implements AuthBackend {
  FirebaseAuthBackend([FirebaseAuth? auth])
    : _auth = auth ?? FirebaseAuth.instance;
  final FirebaseAuth _auth;

  @override
  AuthUser? get currentUser => _toUser(_auth.currentUser);

  @override
  Stream<AuthUser?> get userChanges => _auth.authStateChanges().map(_toUser);

  @override
  Future<void> signInWithEmail(String email, String password) =>
      _auth.signInWithEmailAndPassword(email: email, password: password);

  @override
  Future<void> createWithEmail(String email, String password) =>
      _auth.createUserWithEmailAndPassword(email: email, password: password);

  @override
  Future<void> sendPasswordReset(String email) =>
      _auth.sendPasswordResetEmail(email: email);

  @override
  Future<void> signInWithGoogleIdToken(String idToken) => _auth
      .signInWithCredential(GoogleAuthProvider.credential(idToken: idToken));

  @override
  Future<void> signOut() => _auth.signOut();

  @override
  Future<String?> idToken({bool forceRefresh = false}) async =>
      _auth.currentUser?.getIdToken(forceRefresh);
}

/// google_sign_in v7: initialize once, then authenticate().
class GoogleSignInTokenSource implements GoogleIdTokenSource {
  GoogleSignInTokenSource({required this.serverClientId});
  final String serverClientId;
  Future<void>? _init;

  Future<void> _ensureInit() => _init ??= GoogleSignIn.instance.initialize(
    serverClientId: serverClientId.isEmpty ? null : serverClientId,
  );

  @override
  Future<String?> signIn() async {
    await _ensureInit();
    try {
      final account = await GoogleSignIn.instance.authenticate();
      return account.authentication.idToken;
    } on GoogleSignInException catch (e) {
      if (e.code == GoogleSignInExceptionCode.canceled ||
          e.code == GoogleSignInExceptionCode.interrupted) {
        return null;
      }
      rethrow;
    }
  }

  @override
  Future<void> signOut() async {
    await _ensureInit();
    await GoogleSignIn.instance.signOut();
  }
}
