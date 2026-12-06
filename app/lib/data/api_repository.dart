/// REST + polling implementation of [AirRepository] (LOCAL / FIREBASE modes
/// both use this API; see CONTRACT.md).
library;

import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import 'air_repository.dart';
import 'models.dart';

/// Supplies the bearer token for each request.
abstract interface class AuthTokenProvider {
  /// Returns null when the user is not signed in. After a 401 the caller asks
  /// again with [forceRefresh] and the [rejected] token the server refused, so
  /// the provider can tell a stale token from a fresh one that failed too.
  Future<String?> token({bool forceRefresh = false, String? rejected});
}

/// Static dev token from `--dart-define=LOCAL_DEV_TOKEN=...`.
class LocalTokenProvider implements AuthTokenProvider {
  LocalTokenProvider([String? token])
      : _token = token ?? const String.fromEnvironment('LOCAL_DEV_TOKEN');
  final String _token;

  @override
  Future<String?> token({bool forceRefresh = false, String? rejected}) async =>
      _token.isEmpty ? null : _token;
}

const String kApiUrl = String.fromEnvironment('API_URL', defaultValue: 'http://10.0.2.2:8000');

/// How often the app asks for fresh readings. `--dart-define=POLL_SECONDS=n`.
const int kPollSeconds = int.fromEnvironment('POLL_SECONDS', defaultValue: 2);

class ApiRepository implements AirRepository {
  ApiRepository({
    String? baseUrl,
    AuthTokenProvider? tokenProvider,
    http.Client? client,
    this.pollInterval = const Duration(seconds: kPollSeconds),
    this.maxBackoff = const Duration(seconds: 30),
    this.timeout = const Duration(seconds: 10),
    this.offlineAfterFailures = 3,
    this.requireToken = false,
  })  : _base = _normalizeBase(baseUrl ?? kApiUrl),
        _auth = tokenProvider ?? LocalTokenProvider(),
        _client = client ?? http.Client(),
        _ownsClient = client == null;

  final Duration pollInterval;
  final Duration maxBackoff;
  final Duration timeout;
  final int offlineAfterFailures;

  /// Accounts mode: never poll or send requests without a bearer token.
  final bool requireToken;

  final String _base;
  final AuthTokenProvider _auth;
  final http.Client _client;
  final bool _ownsClient;

  final _devices = StreamController<List<Snapshot>>.broadcast();
  final _status = StreamController<ConnectionStatus>.broadcast();

  List<Snapshot>? _lastGood;
  ConnectionStatus _connection = ConnectionStatus.offline;
  Object? _lastError;
  int _failures = 0;
  int _listeners = 0;
  int _writeEpoch = 0;
  bool _paused = false;
  bool _disposed = false;
  Future<Object?>? _inflight;
  Timer? _timer;

  /// Exposed for tests and diagnostics.
  int get consecutiveFailures => _failures;
  Duration get currentDelay => backoff(pollInterval, maxBackoff, _failures);

  /// 4s, 8s, 16s, 30s, 30s ... (doubling, capped).
  static Duration backoff(Duration base, Duration max, int failures) {
    if (failures <= 0) return base;
    final shift = failures > 20 ? 20 : failures;
    final ms = base.inMilliseconds * (1 << shift);
    return Duration(milliseconds: ms > max.inMilliseconds ? max.inMilliseconds : ms);
  }

  static String _normalizeBase(String url) {
    var u = url.trim();
    while (u.endsWith('/')) {
      u = u.substring(0, u.length - 1);
    }
    return u.endsWith('/api/v1') ? u : '$u/api/v1';
  }

  // ------------------------------------------------------------- streams

  @override
  ConnectionStatus get connection => _connection;

  @override
  Stream<ConnectionStatus> get connectionChanges => _status.stream;

  @override
  Object? get lastError => _lastError;

  @override
  Stream<List<Snapshot>> watchDevices() {
    return Stream<List<Snapshot>>.multi((c) {
      if (_disposed) {
        c.close();
        return;
      }
      final good = _lastGood;
      if (good != null) {
        c.add(good);
      } else if (_lastError != null) {
        c.addError(_lastError!);
      }
      final sub = _devices.stream.listen(c.add, onError: c.addError);
      _listenerAdded();
      c.onCancel = () async {
        await sub.cancel();
        _listenerRemoved();
      };
    });
  }

  @override
  Stream<Snapshot> watchDevice(String id) {
    return watchDevices().map((list) {
      for (final s in list) {
        if (s.deviceId == id) return s;
      }
      throw const ApiException('NOT_FOUND', 'Device not found');
    });
  }

  // ------------------------------------------------------------- polling

  void _listenerAdded() {
    _listeners++;
    if (_listeners == 1) _schedule(Duration.zero);
  }

  void _listenerRemoved() {
    _listeners--;
    if (_listeners <= 0) {
      _listeners = 0;
      _timer?.cancel();
      _timer = null;
    }
  }

  void _schedule(Duration delay) {
    _timer?.cancel();
    _timer = null;
    if (_disposed || _paused || _listeners == 0) return;
    _timer = Timer(delay, _pollTick);
  }

  Future<void> _pollTick() async {
    _timer = null;
    if (_disposed || _paused || _listeners == 0) return;
    await _poll();
    _schedule(currentDelay);
  }

  /// One fetch of the device list. Callers that arrive while a fetch is in
  /// flight share it. With [rethrowErrors] a failure is thrown to the caller.
  Future<void> _poll({bool rethrowErrors = false}) async {
    final err = await (_inflight ??= _pollOnce().whenComplete(() => _inflight = null));
    if (rethrowErrors && err != null) throw err;
  }

  /// Returns the error, or null on success. Never throws.
  Future<Object?> _pollOnce() async {
    final epoch = _writeEpoch;
    try {
      if (requireToken && await _tokenOrNull() == null) {
        // Signed out: forget the last user's data and stay quiet.
        _lastGood = null;
        const err = ApiException('UNAUTHORIZED', 'Not signed in');
        _lastError = err;
        _setStatus(ConnectionStatus.offline);
        if (!_devices.isClosed) _devices.addError(err);
        return err;
      }
      final json = await _request('GET', '/devices');
      final list = Snapshot.listFromJson(json);
      if (_disposed) return null;
      if (epoch == _writeEpoch) _publish(list);
      _failures = 0;
      _lastError = null;
      _setStatus(ConnectionStatus.live);
      return null;
    } catch (e) {
      if (_disposed) return e;
      final err = e is ApiException
          ? e
          : ApiException('BAD_RESPONSE', 'Unreadable response: $e', cause: e);
      _failures++;
      _lastError = err;
      final denied = err.code == 'UNAUTHORIZED';
      // A refused session must not keep showing the previous data.
      if (denied) _lastGood = null;
      _setStatus(
        !denied && _lastGood != null && _failures < offlineAfterFailures
            ? ConnectionStatus.stale
            : ConnectionStatus.offline,
      );
      if (_lastGood == null && !_devices.isClosed) _devices.addError(err);
      return err;
    }
  }

  Future<String?> _tokenOrNull() async {
    try {
      return await _auth.token();
    } catch (_) {
      return null;
    }
  }

  void _publish(List<Snapshot> list) {
    _lastGood = List.unmodifiable(list);
    if (!_devices.isClosed) _devices.add(_lastGood!);
  }

  void _setStatus(ConnectionStatus s) {
    if (_connection == s) return;
    _connection = s;
    if (!_status.isClosed) _status.add(s);
  }

  @override
  Future<void> refresh() => _poll(rethrowErrors: true);

  @override
  void pause() {
    _paused = true;
    _timer?.cancel();
    _timer = null;
  }

  @override
  void resume() {
    if (!_paused) return;
    _paused = false;
    _failures = 0;
    _schedule(Duration.zero);
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _timer?.cancel();
    _timer = null;
    _devices.close();
    _status.close();
    if (_ownsClient) _client.close();
  }

  // ---------------------------------------------------------------- http

  Future<Object?> _request(
    String method,
    String path, {
    Map<String, String>? query,
    Object? body,
  }) async {
    if (_disposed) throw const ApiException('NETWORK', 'Repository disposed');
    final uri = Uri.parse('$_base$path').replace(queryParameters: query);
    var forceRefresh = false;
    String? rejected;
    for (var attempt = 0;; attempt++) {
      final String? token;
      try {
        token = await _auth.token(forceRefresh: forceRefresh, rejected: rejected);
      } catch (e) {
        throw ApiException('UNAUTHORIZED', 'Could not get an auth token: $e', cause: e);
      }
      if (requireToken && token == null) {
        throw const ApiException('UNAUTHORIZED', 'Not signed in');
      }
      final req = http.Request(method, uri)
        ..headers['Accept'] = 'application/json'
        ..headers['Content-Type'] = 'application/json';
      if (token != null) req.headers['Authorization'] = 'Bearer $token';
      if (body != null) req.body = jsonEncode(body);

      http.Response res;
      try {
        res = await http.Response.fromStream(await _client.send(req).timeout(timeout));
      } on TimeoutException catch (e) {
        throw ApiException('TIMEOUT', 'Request timed out after ${timeout.inSeconds}s', cause: e);
      } catch (e) {
        throw ApiException('NETWORK', 'Network error: $e', cause: e);
      }

      if (res.statusCode == 401 && attempt == 0 && token != null) {
        forceRefresh = true; // token may have expired; retry once with a fresh one
        rejected = token;
        continue;
      }
      if (res.statusCode >= 400) throw _errorFrom(res);
      if (res.statusCode == 204 || res.bodyBytes.isEmpty) return null;
      try {
        return jsonDecode(utf8.decode(res.bodyBytes));
      } on FormatException catch (e) {
        throw ApiException('BAD_RESPONSE', 'Response was not JSON', statusCode: res.statusCode, cause: e);
      }
    }
  }

  ApiException _errorFrom(http.Response res) {
    try {
      final j = jsonDecode(utf8.decode(res.bodyBytes));
      final err = (j is Map ? j['error'] : null);
      if (err is Map && err['code'] is String) {
        final d = err['details'];
        return ApiException(
          err['code'] as String,
          (err['message'] as String?) ?? '',
          details: d is List
              ? [for (final x in d) if (x is Map) x.map((k, v) => MapEntry(k.toString(), v))]
              : const [],
          statusCode: res.statusCode,
        );
      }
    } catch (_) {
      // Fall through: body was not the contract error shape.
    }
    final code = switch (res.statusCode) {
      400 => 'INVALID_INPUT',
      401 => 'UNAUTHORIZED',
      403 => 'FORBIDDEN',
      404 => 'NOT_FOUND',
      409 => 'CONFLICT',
      413 => 'PAYLOAD_TOO_LARGE',
      429 => 'RATE_LIMITED',
      503 => 'UPSTREAM_UNAVAILABLE',
      _ => 'INTERNAL',
    };
    return ApiException(code, 'HTTP ${res.statusCode}', statusCode: res.statusCode);
  }

  /// Parse a successful response, mapping schema errors to BAD_RESPONSE.
  T _parse<T>(T Function() f) {
    try {
      return f();
    } on ModelParseException catch (e) {
      throw ApiException('BAD_RESPONSE', e.toString(), cause: e);
    }
  }

  // --------------------------------------------------------------- calls

  void _patchLocal(String id, Snapshot? Function(Snapshot s) f) {
    final good = _lastGood;
    if (good == null) return;
    _writeEpoch++;
    _publish([
      for (final s in good)
        if (s.deviceId == id) ...[?f(s)] else s,
    ]);
  }

  void _upsertLocal(Snapshot s) {
    final good = _lastGood ?? const <Snapshot>[];
    _writeEpoch++;
    _publish([
      ...good.where((x) => x.deviceId != s.deviceId),
      s,
    ]);
  }

  @override
  Future<History> history(String id, HistoryRange range) async {
    final j = await _request('GET', '/devices/${Uri.encodeComponent(id)}/history',
        query: {'range': range.wire});
    return _parse(() => History.fromJson(j));
  }

  @override
  Future<Controls> setControls(
    String id, {
    required ControlMode mode,
    bool? fan,
    bool? mist,
  }) async {
    final body = <String, dynamic>{
      'mode': mode.wire,
      if (mode == ControlMode.manual) ...{'fan': fan ?? false, 'mist': mist ?? false},
    };
    final j = await _request('PUT', '/devices/${Uri.encodeComponent(id)}/controls', body: body);
    final c = _parse(() => Controls.fromJson(j));
    _patchLocal(id, (s) => s.copyWith(controls: c));
    return c;
  }

  @override
  Future<Snapshot> claim({
    required String deviceId,
    required String claimCode,
    required String name,
    required String room,
  }) async {
    final j = await _request('POST', '/devices/claim', body: {
      'device_id': deviceId,
      'claim_code': claimCode,
      'name': name,
      'room': room,
    });
    final s = _parse(() => Snapshot.fromJson(j));
    _upsertLocal(s);
    return s;
  }

  @override
  Future<ShareCode> share(String id) async {
    final j = await _request('POST', '/devices/${Uri.encodeComponent(id)}/share');
    return _parse(() => ShareCode.fromJson(j));
  }

  @override
  Future<Snapshot> join(String code) async {
    final j = await _request('POST', '/devices/join', body: {'code': code});
    final s = _parse(() => Snapshot.fromJson(j));
    _upsertLocal(s);
    return s;
  }

  @override
  Future<List<Member>> members(String id) async {
    final j = await _request('GET', '/devices/${Uri.encodeComponent(id)}/members');
    return _parse(() => Member.listFromJson(j));
  }

  @override
  Future<void> removeMember(String id, String uid) async {
    await _request('DELETE',
        '/devices/${Uri.encodeComponent(id)}/members/${Uri.encodeComponent(uid)}');
  }

  @override
  Future<Snapshot> rename(String id, {String? name, String? room}) async {
    final body = <String, dynamic>{'name': ?name, 'room': ?room};
    final j = await _request('PATCH', '/devices/${Uri.encodeComponent(id)}', body: body);
    final s = _parse(() => Snapshot.fromJson(j));
    _upsertLocal(s);
    return s;
  }

  @override
  Future<void> remove(String id) async {
    await _request('DELETE', '/devices/${Uri.encodeComponent(id)}');
    _patchLocal(id, (_) => null);
  }

  @override
  Future<AlertPrefs> getAlerts() async {
    final j = await _request('GET', '/me/alerts');
    return _parse(() => AlertPrefs.fromJson(j));
  }

  @override
  Future<AlertPrefs> putAlerts(AlertPrefs prefs) async {
    final j = await _request('PUT', '/me/alerts', body: prefs.toJson());
    return _parse(() => AlertPrefs.fromJson(j));
  }

  @override
  Future<List<AppEvent>> events({int limit = 50}) async {
    final j = await _request('GET', '/me/events', query: {'limit': '$limit'});
    return _parse(() => AppEvent.listFromJson(j));
  }
}
