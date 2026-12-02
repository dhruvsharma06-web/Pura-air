import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:pura_air/data/air_repository.dart';
import 'package:pura_air/data/api_repository.dart';
import 'package:pura_air/data/models.dart';

import 'models_test.dart' show snapshotJson;

http.Response ok(Object body, [int code = 200]) =>
    http.Response(jsonEncode(body), code, headers: {'content-type': 'application/json'});

Map<String, dynamic> devices() => {
      'devices': [jsonDecode(snapshotJson)]
    };

ApiRepository repo(MockClient c, {int fail = 3}) => ApiRepository(
      baseUrl: 'http://x',
      client: c,
      tokenProvider: LocalTokenProvider('tok'),
      pollInterval: const Duration(milliseconds: 20),
      maxBackoff: const Duration(milliseconds: 80),
      timeout: const Duration(milliseconds: 200),
      offlineAfterFailures: fail,
    );

void main() {
  test('backoff doubles and caps', () {
    const b = Duration(seconds: 4), m = Duration(seconds: 30);
    expect(ApiRepository.backoff(b, m, 0), b);
    expect(ApiRepository.backoff(b, m, 1), const Duration(seconds: 8));
    expect(ApiRepository.backoff(b, m, 2), const Duration(seconds: 16));
    expect(ApiRepository.backoff(b, m, 3), m);
    expect(ApiRepository.backoff(b, m, 99), m);
  });

  test('polls with bearer token, emits, goes live', () async {
    final seen = <http.BaseRequest>[];
    final r = repo(MockClient((req) async {
      seen.add(req);
      return ok(devices());
    }));
    final first = await r.watchDevices().first;
    expect(first.single.deviceId, 'PA-001');
    expect(r.connection, ConnectionStatus.live);
    expect(seen.first.headers['Authorization'], 'Bearer tok');
    expect(seen.first.url.toString(), 'http://x/api/v1/devices');
    r.dispose();
  });

  test('errors: keeps last good data, stale then offline, recovers', () async {
    var mode = 'ok';
    var calls = 0;
    final r = repo(MockClient((req) async {
      calls++;
      if (mode == 'ok') return ok(devices());
      if (mode == 'boom') throw http.ClientException('socket down');
      return ok({'error': {'code': 'UPSTREAM_UNAVAILABLE', 'message': 'busy'}}, 503);
    }));
    final states = <ConnectionStatus>[];
    final sub = r.connectionChanges.listen(states.add);
    final data = <List<Snapshot>>[];
    final dsub = r.watchDevices().listen(data.add);

    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(r.connection, ConnectionStatus.live);

    mode = 'boom';
    await Future<void>.delayed(const Duration(milliseconds: 400));
    expect(r.connection, ConnectionStatus.offline);
    expect(r.consecutiveFailures, greaterThanOrEqualTo(3));
    expect(r.lastError, isA<ApiException>().having((e) => e.code, 'code', 'NETWORK'));
    expect(states, contains(ConnectionStatus.stale));
    // last good data still served to a new listener
    expect((await r.watchDevices().first).single.name, 'Bedroom');

    mode = '503';
    await Future<void>.delayed(const Duration(milliseconds: 200));
    expect((r.lastError as ApiException).code, 'UPSTREAM_UNAVAILABLE');

    mode = 'ok';
    await Future<void>.delayed(const Duration(milliseconds: 300));
    expect(r.connection, ConnectionStatus.live);
    expect(r.consecutiveFailures, 0);
    expect(r.lastError, isNull);
    expect(calls, greaterThan(5));
    await sub.cancel();
    await dsub.cancel();
    r.dispose();
  });

  test('first load failure surfaces as a stream error', () async {
    final r = repo(MockClient((_) async => ok({'error': {'code': 'UNAUTHORIZED', 'message': 'no'}}, 401)));
    await expectLater(r.watchDevices(), emitsError(isA<ApiException>().having((e) => e.code, 'code', 'UNAUTHORIZED')));
    expect(r.connection, ConnectionStatus.offline);
    r.dispose();
  });

  test('timeout maps to TIMEOUT', () async {
    final r = repo(MockClient((_) => Completer<http.Response>().future));
    await expectLater(r.refresh(), throwsA(isA<ApiException>().having((e) => e.code, 'code', 'TIMEOUT')));
    r.dispose();
  });

  test('bad payload maps to BAD_RESPONSE, not a crash', () async {
    final r = repo(MockClient((_) async => ok({'devices': [{'device_id': 'x'}]})));
    await expectLater(r.refresh(), throwsA(isA<ApiException>().having((e) => e.code, 'code', 'BAD_RESPONSE')));
    r.dispose();
  });

  test('stops polling when listeners leave and on pause; resumes', () async {
    var calls = 0;
    final r = repo(MockClient((_) async {
      calls++;
      return ok(devices());
    }));
    final sub = r.watchDevices().listen((_) {});
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(calls, greaterThan(1));
    r.pause();
    await Future<void>.delayed(const Duration(milliseconds: 40));
    final paused = calls;
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(calls, paused);
    r.resume();
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(calls, greaterThan(paused));
    await sub.cancel();
    await Future<void>.delayed(const Duration(milliseconds: 40));
    final stopped = calls;
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(calls, stopped);
    r.dispose();
  });

  test('setControls sends PUT body and patches cache', () async {
    late http.Request put;
    final r = repo(MockClient((req) async {
      if (req.method == 'PUT') {
        put = req;
        return ok({'mode': 'MANUAL', 'fan': true, 'mist': true, 'updated_by': 'user'});
      }
      return ok(devices());
    }));
    await r.refresh();
    final c = await r.setControls('PA-001', mode: ControlMode.manual, fan: true, mist: true);
    expect(jsonDecode(put.body), {'mode': 'MANUAL', 'fan': true, 'mist': true});
    expect(put.url.path, '/api/v1/devices/PA-001/controls');
    expect(c.fan, isTrue);
    final cached = await r.watchDevices().first;
    expect(cached.single.controls.fan, isTrue);
    r.dispose();
  });

  test('error shape parsed with details and friendly message', () async {
    final r = repo(MockClient((_) async => ok({
          'error': {
            'code': 'RATE_LIMITED',
            'message': 'slow down',
            'details': [{'field': 'x', 'reason': 'y'}]
          }
        }, 429)));
    try {
      await r.claim(deviceId: 'PA-009', claimCode: 'abcd', name: 'n', room: 'other');
      fail('should throw');
    } on ApiException catch (e) {
      expect(e.code, 'RATE_LIMITED');
      expect(e.statusCode, 429);
      expect(e.details.single['field'], 'x');
      expect(e.friendlyMessage, contains('wait'));
    }
    r.dispose();
  });

  test('204 delete and dispose is idempotent', () async {
    final r = repo(MockClient((req) async => req.method == 'DELETE' ? http.Response('', 204) : ok(devices())));
    await r.refresh();
    await r.remove('PA-001');
    expect(await r.watchDevices().first, isEmpty);
    r.dispose();
    r.dispose();
  });
}
