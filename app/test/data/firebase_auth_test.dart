import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart' show FirebaseAuthException;
import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/auth_service.dart';
import 'package:pura_air/data/firebase/auth_backend.dart';
import 'package:pura_air/data/firebase/firebase_auth_service.dart';
import 'package:pura_air/data/firebase/firebase_bootstrap.dart';
import 'package:pura_air/data/firebase/firebase_config.dart';
import 'package:pura_air/data/firebase/firebase_token_provider.dart';
import 'package:pura_air/data/firebase/push_registrar.dart';

class FakeBackend implements AuthBackend {
  AuthUser? user;
  final changes = StreamController<AuthUser?>.broadcast(sync: true);
  String? errorCode;
  final calls = <String>[];
  final forced = <bool>[];

  void _maybeThrow() {
    if (errorCode != null) throw FirebaseAuthException(code: errorCode!);
  }

  @override
  AuthUser? get currentUser => user;
  @override
  Stream<AuthUser?> get userChanges => changes.stream;
  @override
  Future<void> signInWithEmail(String email, String password) async {
    calls.add('signIn:$email');
    _maybeThrow();
    user = const AuthUser(uid: 'u1');
    changes.add(user);
  }

  @override
  Future<void> createWithEmail(String email, String password) async {
    calls.add('create:$email');
    _maybeThrow();
  }

  @override
  Future<void> sendPasswordReset(String email) async {
    calls.add('reset:$email');
    _maybeThrow();
  }

  @override
  Future<void> signInWithGoogleIdToken(String idToken) async {
    calls.add('google:$idToken');
    _maybeThrow();
  }

  @override
  Future<void> signOut() async {
    calls.add('signOut');
    user = null;
    changes.add(null);
  }

  @override
  Future<String?> idToken({bool forceRefresh = false}) async {
    forced.add(forceRefresh);
    return forceRefresh ? 'fresh' : 'cached';
  }
}

class FakeGoogle implements GoogleIdTokenSource {
  String? token = 'gid';
  bool signedOut = false;
  @override
  Future<String?> signIn() async => token;
  @override
  Future<void> signOut() async => signedOut = true;
}

class FakeMessaging implements PushMessaging {
  bool permitted = false;
  bool grant = true;
  int prompts = 0;
  int deleted = 0;
  final refresh = StreamController<String>.broadcast(sync: true);
  @override
  Future<bool> isPermitted() async => permitted;
  @override
  Future<bool> requestPermission() async {
    prompts++;
    permitted = grant;
    return grant;
  }

  @override
  Future<String?> getToken() async => 'fcm1';
  @override
  Stream<String> get onTokenRefresh => refresh.stream;
  @override
  Future<void> deleteToken() async => deleted++;
}

class FakePushApi implements PushApi {
  final log = <String>[];
  bool fail = false;
  @override
  Future<void> put(String token) async {
    if (fail) throw StateError('down');
    log.add('put:$token');
  }

  @override
  Future<void> delete(String token) async {
    if (fail) throw StateError('down');
    log.add('delete:$token');
  }
}

Future<void> settle() => Future<void>.delayed(Duration.zero);

void main() {
  group('error mapping', () {
    test('account existence is never revealed on sign-in', () {
      for (final c in ['user-not-found', 'wrong-password', 'invalid-credential']) {
        expect(mapFirebaseAuthCode(c), 'invalid-credential');
      }
      expect(mapFirebaseAuthCode('network-request-failed'), 'network');
      expect(mapFirebaseAuthCode('weird'), 'unknown');
    });

    test('service throws friendly AuthException', () async {
      final b = FakeBackend()..errorCode = 'wrong-password';
      final s = FirebaseAuthService(backend: b, google: FakeGoogle());
      await expectLater(
        s.signInEmail('a@b.c', 'x'),
        throwsA(isA<AuthException>().having((e) => e.code, 'code', 'invalid-credential')),
      );
    });

    test('register with used email does not confirm the account', () async {
      final b = FakeBackend()..errorCode = 'email-already-in-use';
      final s = FirebaseAuthService(backend: b, google: FakeGoogle());
      await expectLater(
        s.registerEmail('a@b.c', 'secret1'),
        throwsA(isA<AuthException>().having((e) => e.code, 'code', 'unknown')),
      );
    });

    test('reset for unknown email succeeds silently', () async {
      final b = FakeBackend()..errorCode = 'user-not-found';
      final s = FirebaseAuthService(backend: b, google: FakeGoogle());
      await s.sendReset('nobody@x.y');
    });

    test('reset still reports real failures', () async {
      final b = FakeBackend()..errorCode = 'too-many-requests';
      final s = FirebaseAuthService(backend: b, google: FakeGoogle());
      await expectLater(s.sendReset('a@b.c'),
          throwsA(isA<AuthException>().having((e) => e.code, 'code', 'too-many-requests')));
    });
  });

  group('Google', () {
    test('exchanges the id token', () async {
      final b = FakeBackend();
      final s = FirebaseAuthService(backend: b, google: FakeGoogle());
      await s.signInGoogle();
      expect(b.calls, ['google:gid']);
    });

    test('back-out becomes cancelled', () async {
      final g = FakeGoogle()..token = null;
      final s = FirebaseAuthService(backend: FakeBackend(), google: g);
      await expectLater(s.signInGoogle(),
          throwsA(isA<AuthException>().having((e) => e.code, 'code', 'cancelled')));
    });
  });

  group('push', () {
    late FakeBackend b;
    late FakeMessaging m;
    late FakePushApi api;
    late FirebaseAuthService s;
    late List<String> logs;

    setUp(() {
      b = FakeBackend();
      m = FakeMessaging();
      api = FakePushApi();
      logs = [];
      final push = PushRegistrar(messaging: m, api: api, log: logs.add);
      s = FirebaseAuthService(backend: b, google: FakeGoogle(), push: push);
    });

    test('sign-in does not prompt and skips registration without permission', () async {
      await s.signInEmail('a@b.c', 'x');
      await settle();
      expect(m.prompts, 0);
      expect(api.log, isEmpty);
    });

    test('sign-in registers when permission was already granted', () async {
      m.permitted = true;
      await s.signInEmail('a@b.c', 'x');
      await settle();
      expect(api.log, ['put:fcm1']);
      expect(m.prompts, 0);
    });

    test('sign-out deletes the token first, then signs out', () async {
      m.permitted = true;
      await s.signInEmail('a@b.c', 'x');
      await settle();
      await s.signOut();
      expect(api.log, ['put:fcm1', 'delete:fcm1']);
      expect(b.calls.last, 'signOut');
      expect(m.deleted, 1);
    });

    test('push failures are logged and never block sign-out', () async {
      m.permitted = true;
      await s.signInEmail('a@b.c', 'x');
      await settle();
      api.fail = true;
      await s.signOut();
      expect(b.calls.last, 'signOut');
      expect(logs, isNotEmpty);
    });

    test('permission is requested only by enableAlerts', () async {
      final push = PushRegistrar(messaging: m, api: api, log: logs.add);
      expect(await push.enableAlerts(), isTrue);
      expect(m.prompts, 1);
      expect(api.log, ['put:fcm1']);
    });

    test('denied permission registers nothing', () async {
      m.grant = false;
      final push = PushRegistrar(messaging: m, api: api, log: logs.add);
      expect(await push.enableAlerts(), isFalse);
      expect(api.log, isEmpty);
    });
  });

  group('token provider', () {
    test('passes tokens through', () async {
      final t = FirebaseTokenProvider(FakeBackend(), onSignOut: () async {});
      expect(await t.token(), 'cached');
      expect(await t.token(forceRefresh: true), 'fresh');
    });

    test('parallel 401s share one refresh and do not sign out', () async {
      final b = FakeBackend();
      var outs = 0;
      final t = FirebaseTokenProvider(b, onSignOut: () async => outs++);
      final r = await Future.wait([
        t.token(forceRefresh: true, rejected: 'old'),
        t.token(forceRefresh: true, rejected: 'old'),
        t.token(forceRefresh: true, rejected: 'old'),
      ]);
      expect(r, ['fresh', 'fresh', 'fresh']);
      expect(b.forced, [true]);
      expect(outs, 0);
    });

    test('late 401 for the replaced token gets the current one', () async {
      final b = FakeBackend();
      var outs = 0;
      final t = FirebaseTokenProvider(b, onSignOut: () async => outs++);
      await t.token(forceRefresh: true, rejected: 'old');
      expect(await t.token(forceRefresh: true, rejected: 'old'), 'cached');
      expect(outs, 0);
    });

    test('the refreshed token being refused too signs out', () async {
      final b = FakeBackend();
      var outs = 0;
      final t = FirebaseTokenProvider(b, onSignOut: () async => outs++);
      final fresh = await t.token(forceRefresh: true, rejected: 'old');
      expect(await t.token(forceRefresh: true, rejected: fresh), isNull);
      expect(outs, 1);
    });

    test('a 401 long after the last refresh refreshes again, no sign-out', () async {
      final b = FakeBackend();
      var outs = 0;
      var now = DateTime(2026, 12, 6, 10);
      final t = FirebaseTokenProvider(b, onSignOut: () async => outs++, clock: () => now);
      final fresh = await t.token(forceRefresh: true, rejected: 'old');
      now = now.add(const Duration(minutes: 30));
      expect(await t.token(forceRefresh: true, rejected: fresh), 'fresh');
      expect(b.forced, [true, true]);
      expect(outs, 0);
    });
  });

  group('config', () {
    test('missing config yields a clear error and never initialises', () async {
      var called = false;
      final r = await initFirebase(
        config: const FirebaseConfig(apiKey: 'k'),
        initializer: (_) async => called = true,
      );
      expect(r.ok, isFalse);
      expect(r.error, contains('FIREBASE_APP_ID'));
      expect(r.error, contains('FIREBASE_PROJECT_ID'));
      expect(called, isFalse);
    });

    test('complete config initialises with options', () async {
      String? project;
      final r = await initFirebase(
        config: const FirebaseConfig(apiKey: 'k', appId: 'a', projectId: 'p', senderId: 's'),
        initializer: (o) async => project = o.projectId,
      );
      expect(r.ok, isTrue);
      expect(project, 'p');
    });

    test('initializer failure is reported, not thrown', () async {
      final r = await initFirebase(
        config: const FirebaseConfig(apiKey: 'k', appId: 'a', projectId: 'p', senderId: 's'),
        initializer: (_) async => throw StateError('boom'),
      );
      expect(r.ok, isFalse);
    });
  });
}
