import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart' show Color, Colors;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:pura_air/data/air_repository.dart';
import 'package:pura_air/data/api_repository.dart';
import 'package:pura_air/data/auth_service.dart';
import 'package:pura_air/data/demo_repository.dart';
import 'package:pura_air/design/tokens.dart';
import 'package:pura_air/state/auth_providers.dart';
import 'package:pura_air/state/providers.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'models_test.dart' show snapshotJson;

http.Response ok(Object body, [int code = 200]) =>
    http.Response(jsonEncode(body), code, headers: {'content-type': 'application/json'});

Map<String, dynamic> devices() => {
      'devices': [jsonDecode(snapshotJson)]
    };

ApiRepository repo(MockClient c, {bool requireToken = false, AuthTokenProvider? tokens}) => ApiRepository(
      baseUrl: 'http://x',
      client: c,
      tokenProvider: tokens ?? LocalTokenProvider('tok'),
      pollInterval: const Duration(milliseconds: 20),
      maxBackoff: const Duration(milliseconds: 80),
      timeout: const Duration(milliseconds: 500),
      requireToken: requireToken,
    );

class NoToken implements AuthTokenProvider {
  @override
  Future<String?> token({bool forceRefresh = false, String? rejected}) async => null;
}

class FakeAccounts implements AuthService {
  AuthUser? _u = const AuthUser(uid: 'a');
  final _c = StreamController<AuthUser?>.broadcast(sync: true);
  void set(AuthUser? u) {
    _u = u;
    _c.add(u);
  }

  @override
  bool get requiresSignIn => true;
  @override
  AuthUser? get current => _u;
  @override
  Stream<AuthUser?> get user => _c.stream;
  @override
  Future<void> signInEmail(String e, String p) async {}
  @override
  Future<void> registerEmail(String e, String p) async {}
  @override
  Future<void> sendReset(String e) async {}
  @override
  Future<void> signInGoogle() async {}
  @override
  Future<void> signOut() async => set(null);
}

double ratio(Color a, Color b) {
  final la = a.computeLuminance(), lb = b.computeLuminance();
  final hi = la > lb ? la : lb, lo = la > lb ? lb : la;
  return (hi + .05) / (lo + .05);
}

void main() {
  group('api repository sessions', () {
    test('persistent 401 clears last-good data and emits the error', () async {
      var denied = false;
      final r = repo(MockClient((req) async => denied
          ? ok({'error': {'code': 'UNAUTHORIZED', 'message': 'no'}}, 401)
          : ok(devices())));
      final seen = <Object>[];
      final sub = r.watchDevices().listen((_) {}, onError: seen.add);
      await r.refresh();
      expect(r.connection, ConnectionStatus.live);
      denied = true;
      await expectLater(r.refresh(), throwsA(isA<ApiException>()));
      expect(r.connection, ConnectionStatus.offline);
      await Future<void>.delayed(const Duration(milliseconds: 5));
      expect(seen.whereType<ApiException>().map((e) => e.code), contains('UNAUTHORIZED'));
      // A new listener gets the error, not the previous data.
      final late = <Object>[];
      final data = <Object>[];
      final sub2 = r.watchDevices().listen(data.add, onError: late.add);
      await Future<void>.delayed(const Duration(milliseconds: 5));
      expect(data, isEmpty);
      expect(late, isNotEmpty);
      await sub.cancel();
      await sub2.cancel();
      r.dispose();
    });

    test('without a token nothing is requested', () async {
      var calls = 0;
      final r = repo(MockClient((req) async {
        calls++;
        return ok(devices());
      }), requireToken: true, tokens: NoToken());
      await expectLater(r.refresh(), throwsA(isA<ApiException>()));
      expect(calls, 0);
      r.dispose();
    });

    test('refresh awaits the poll already in flight', () async {
      final gate = Completer<void>();
      var calls = 0;
      final r = repo(MockClient((req) async {
        calls++;
        await gate.future;
        return ok(devices());
      }));
      final a = r.refresh();
      final b = r.refresh();
      var done = false;
      unawaited(b.then((_) => done = true));
      await Future<void>.delayed(const Duration(milliseconds: 10));
      expect(done, isFalse);
      gate.complete();
      await Future.wait([a, b]);
      expect(calls, 1);
      expect(r.connection, ConnectionStatus.live);
      r.dispose();
    });
  });

  group('account scope', () {
    Future<(ProviderContainer, FakeAccounts, List<DemoRepository>)> boot() async {
      SharedPreferences.setMockInitialValues({'selected_device_id': 'PA-003'});
      final accounts = FakeAccounts();
      final made = <DemoRepository>[];
      final c = ProviderContainer(overrides: [
        authServiceProvider.overrideWithValue(accounts),
        airRepositoryProvider.overrideWith((ref) {
          ref.watch(authUidProvider);
          final r = DemoRepository(
              now: () => DateTime.utc(2026, 12, 2, 12),
              latency: Duration.zero,
              tickInterval: const Duration(hours: 1));
          made.add(r);
          ref.onDispose(r.dispose);
          return r;
        }),
      ]);
      addTearDown(c.dispose);
      c.listen(selectedDeviceIdProvider, (_, _) {});
      c.listen(controlActionsProvider, (_, _) {});
      c.listen(authUserProvider, (_, _) {});
      c.read(airRepositoryProvider);
      await Future<void>.delayed(const Duration(milliseconds: 20));
      return (c, accounts, made);
    }

    test('sign-out drops the repository, selection and saved choice', () async {
      final (c, accounts, made) = await boot();
      expect(c.read(selectedDeviceIdProvider), 'PA-003');
      accounts.set(null);
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(c.read(authUidProvider), isNull);
      expect(c.read(selectedDeviceIdProvider), isNull);
      expect((await SharedPreferences.getInstance()).getString('selected_device_id'), isNull);
      c.read(airRepositoryProvider);
      expect(made.length, 2);
    });

    test('a different account gets a new repository and no old choice', () async {
      final (c, accounts, made) = await boot();
      accounts.set(const AuthUser(uid: 'b'));
      await Future<void>.delayed(const Duration(milliseconds: 20));
      c.read(airRepositoryProvider);
      expect(made.length, 2);
      expect(c.read(authUidProvider), 'b');
    });
  });

  group('tokens', () {
    test('light inkFaint reads at 4.5:1 or better on the lightest to darkest backdrop', () {
      const t = AirTokens.light;
      expect(ratio(t.inkFaint, const Color(0xFFD3D9DC)), greaterThan(4.5));
      expect(ratio(t.inkFaint, const Color(0xFFF1F3F4)), greaterThan(4.5));
      // Over the glass panel on the darkest base.
      final onGlass = Color.alphaBlend(t.glass, const Color(0xFFD3D9DC));
      expect(ratio(t.inkFaint, onGlass), greaterThan(4.5));
      expect(ratio(t.warm, Colors.white), greaterThan(3.0));
    });
  });
}
