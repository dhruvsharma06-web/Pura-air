/// In-app SIMULATOR used when BACKEND=demo.
///
/// Every home is a well-mixed room with a mass balance per pollutant:
///   dC/dt = pen*ach*Cout - (ach + dep + CADR(fan)/V) * C + S(t)
/// integrated exactly per step (C relaxes towards its steady state), so any
/// step size is stable. Everything is labelled source "simulator" and model
/// version "demo". Deterministic for a given seed and start time.
library;

import 'dart:async';
import 'dart:math';

import 'air_repository.dart';
import 'models.dart';
import 'naqi.dart';

const String kDemoModelVersion = 'demo';

const int _min = 60000;
const int _hour = 3600000;
const int _day = 86400000;
const int _istOffset = 19800000; // Mumbai, UTC+5:30
const int _bucketMs = 5 * _min;
const int _liveStepSec = 20;
const double _cadrFanOn = 120; // m3/h of clean air when the fan is on
const double _confidenceThreshold = 0.55;

class _Rate {
  const _Rate(this.pm25, this.pm10, this.co2, this.voc, this.hum);
  final double pm25, pm10, co2, voc, hum; // per hour, at intensity 1, room factor 1
}

const Map<String, _Rate> _rates = {
  'cooking': _Rate(900, 1200, 900, 400, 8),
  'smoke': _Rate(1800, 2000, 300, 900, 1),
  'dust': _Rate(300, 3000, 0, 0, 0),
};

// How much of a household event reaches each room type.
const Map<String, Map<String, double>> _roomFactor = {
  'cooking': {'kitchen': 1.0, 'living': 0.35, 'bedroom': 0.12, 'office': 0.2, 'other': 0.3},
  'smoke': {'kitchen': 0.3, 'living': 1.0, 'bedroom': 0.35, 'office': 0.2, 'other': 0.5},
  'dust': {'kitchen': 0.8, 'living': 0.8, 'bedroom': 0.6, 'office': 0.6, 'other': 0.7},
};

class _Ev {
  const _Ev(this.kind, this.startMs, this.endMs, this.intensity, {this.manual = false});
  final String kind;
  final int startMs, endMs;
  final double intensity;
  final bool manual;
}

class _Src {
  double pm25 = 0, pm10 = 0, co2 = 0, voc = 0, hum = 0;
  String? kind; // dominant active event
  double domShare = 0;
  int domStartMs = 0;
}

class _Home {
  _Home({
    required this.id,
    required this.name,
    required this.room,
    required this.volume,
    required this.ach,
    required this.pen,
    required this.rng,
    this.smoke = 0,
    required this.controls,
  });

  final String id;
  String name;
  String room;
  final double volume, ach, pen;

  /// Steady indoor smoke, ug/m3 per hour. Zero for normal rooms.
  final double smoke;
  final Random rng;
  Role role = Role.owner;
  Controls controls;
  final List<_Ev> manual = [];

  // True state.
  double pm25 = 18, pm10 = 40, co2 = 480, temp = 27, hum = 65, voc = 4;

  // Latest synthesized outputs.
  Reading? reading;
  Aqi? aqi;
  Forecast? forecast;
  Cause? cause;
  DateTime? lastSeen;

  // Auto controller memory.
  double pmSlow = 18;

  // Alert edge detectors.
  bool aqiHigh = false;
  bool forecastHigh = false;

  // 5-minute history buffer.
  final List<HistoryPoint> hist = [];
  double aPm25 = 0, aPm10 = 0, aCo2 = 0, aTemp = 0, aHum = 0;
  int aN = 0;
}

class DemoRepository implements AirRepository {
  DemoRepository({
    this.seed = 7,
    DateTime Function()? now,
    this.latency = const Duration(milliseconds: 250),
    this.simulateErrors = false,
    this.tickInterval = const Duration(seconds: 4),
  }) {
    final n = (now ?? DateTime.now)().toUtc().millisecondsSinceEpoch;
    _simMs = n - n % _bucketMs;
    _addHome('PA-001', 'Bedroom', 'bedroom');
    _addHome('PA-002', 'Kitchen', 'kitchen');
    _addHome('PA-003', 'Living room', 'living');
    // Always smoky, so the bad-air screens can be reviewed at any time.
    _addHome('PA-004', 'Workshop', 'other', smoke: 720);
    _members['PA-001'] = [const Member(uid: _me, role: Role.owner), const Member(uid: 'demo-guest', role: Role.member)];
    _events.sort((a, b) => b.ts.compareTo(a.ts));
  }

  static const _me = 'demo-user';

  final int seed;

  /// Artificial delay on every call (set to zero in tests).
  Duration latency;

  /// When true every remote call throws UPSTREAM_UNAVAILABLE and the link is
  /// reported offline.
  bool simulateErrors;
  final Duration tickInterval;

  final List<_Home> _homes = [];
  final Map<int, List<_Ev>> _evCache = {};
  final Map<String, List<Member>> _members = {};
  final Map<String, (String, DateTime)> _codes = {};
  final List<AppEvent> _events = [];
  AlertPrefs _alerts = AlertPrefs.defaults;
  late int _simMs;
  int _evSeq = 0;
  int _listeners = 0;
  bool _paused = false;
  bool _disposed = false;
  Timer? _timer;
  ConnectionStatus _connection = ConnectionStatus.live;
  Object? _lastError;

  final _devices = StreamController<List<Snapshot>>.broadcast();
  final _status = StreamController<ConnectionStatus>.broadcast();

  // ------------------------------------------------------------ public API

  /// Current simulated time.
  DateTime get simTime => DateTime.fromMillisecondsSinceEpoch(_simMs, isUtc: true);

  /// Snapshots as of now, without any async hop.
  List<Snapshot> get current => List.unmodifiable([for (final h in _homes) _snapshot(h)]);

  /// Start a demo event. [kind] is 'cooking', 'smoke' or 'dust'. With no
  /// [deviceId] it applies to every home; the source is at full strength in the
  /// targeted room regardless of room type.
  void triggerEvent(String kind, {String? deviceId}) {
    final rate = _rates[kind];
    if (rate == null) throw ArgumentError.value(kind, 'kind', "expected 'cooking', 'smoke' or 'dust'");
    final mins = kind == 'cooking' ? 25 : 15;
    for (final h in _homes) {
      if (deviceId != null && h.id != deviceId) continue;
      h.manual.add(_Ev(kind, _simMs, _simMs + mins * _min, 1.5, manual: true));
    }
  }

  /// Advance simulated time (multiple of 20 s) and publish once.
  void advance(Duration d) {
    final steps = d.inSeconds ~/ _liveStepSec;
    for (var i = 0; i < steps; i++) {
      _liveStep();
    }
    _publish();
  }

  // ---------------------------------------------------------------- streams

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
      c.add(current);
      final sub = _devices.stream.listen(c.add, onError: c.addError);
      _listeners++;
      _startTimer();
      c.onCancel = () async {
        await sub.cancel();
        if (--_listeners <= 0) {
          _listeners = 0;
          _timer?.cancel();
          _timer = null;
        }
      };
    });
  }

  @override
  Stream<Snapshot> watchDevice(String id) => watchDevices().map((l) {
        for (final s in l) {
          if (s.deviceId == id) return s;
        }
        throw const ApiException('NOT_FOUND', 'Device not found');
      });

  void _startTimer() {
    if (_timer != null || _paused || _disposed || _listeners == 0) return;
    _timer = Timer.periodic(tickInterval, (_) => _onTick());
  }

  void _onTick() {
    if (simulateErrors) {
      _lastError = const ApiException('UPSTREAM_UNAVAILABLE', 'Simulated outage');
      _setStatus(ConnectionStatus.offline);
      return;
    }
    _lastError = null;
    _setStatus(ConnectionStatus.live);
    _liveStep();
    _publish();
  }

  void _setStatus(ConnectionStatus s) {
    if (_connection == s) return;
    _connection = s;
    if (!_status.isClosed) _status.add(s);
  }

  void _publish() {
    if (!_devices.isClosed) _devices.add(current);
  }

  @override
  Future<void> refresh() => _guard(() async {
        _publish();
      });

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
    _startTimer();
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _timer?.cancel();
    _timer = null;
    _devices.close();
    _status.close();
  }

  Future<T> _guard<T>(FutureOr<T> Function() f) async {
    if (latency > Duration.zero) await Future<void>.delayed(latency);
    if (_disposed) throw const ApiException('NETWORK', 'Repository disposed');
    if (simulateErrors) {
      throw const ApiException('UPSTREAM_UNAVAILABLE', 'Simulated outage');
    }
    return f();
  }

  // ------------------------------------------------------------ remote calls

  _Home _find(String id) {
    for (final h in _homes) {
      if (h.id == id) return h;
    }
    throw const ApiException('NOT_FOUND', 'Device not found');
  }

  void _requireOwner(_Home h) {
    if (h.role != Role.owner) {
      throw const ApiException('FORBIDDEN', 'Only the owner can do that');
    }
  }

  @override
  Future<History> history(String id, HistoryRange range) => _guard(() {
        final h = _find(id);
        final (n, group) = switch (range) {
          HistoryRange.hour => (12, 1),
          HistoryRange.day => (288, 1),
          HistoryRange.week => (2016, 6),
        };
        final src = h.hist.length > n ? h.hist.sublist(h.hist.length - n) : h.hist;
        final pts = <HistoryPoint>[];
        for (var i = 0; i < src.length; i += group) {
          final chunk = src.sublist(i, min(i + group, src.length));
          pts.add(group == 1 ? chunk.first : _mean(chunk));
        }
        return History(range: range, bucketSeconds: group * 300, points: List.unmodifiable(pts));
      });

  HistoryPoint _mean(List<HistoryPoint> c) {
    double avg(double? Function(HistoryPoint) f) =>
        c.map((p) => f(p) ?? 0).reduce((a, b) => a + b) / c.length;
    final pm25 = avg((p) => p.pm25), pm10 = avg((p) => p.pm10);
    return HistoryPoint(
      ts: c.last.ts,
      pm25: _r1(pm25),
      pm10: _r1(pm10),
      aqi: naqi(pm25, pm10).value,
      co2Ppm: avg((p) => p.co2Ppm).roundToDouble(),
      temperatureC: _r1(avg((p) => p.temperatureC)),
      humidityPct: _r1(avg((p) => p.humidityPct)),
    );
  }

  @override
  Future<Controls> setControls(
    String id, {
    required ControlMode mode,
    bool? fan,
    bool? mist,
  }) =>
      _guard(() {
        final h = _find(id);
        final prev = h.controls;
        var f = prev.fan, m = prev.mist;
        String? reason;
        switch (mode) {
          case ControlMode.manual:
            f = fan ?? prev.fan;
            m = mist ?? prev.mist;
            reason = 'Set by you';
          case ControlMode.eco:
            f = true;
            m = false;
            reason = 'Eco mode';
          case ControlMode.power:
            f = true;
            m = true;
            reason = 'Power mode';
          case ControlMode.smart:
            reason = prev.reason;
        }
        h.controls = Controls(
          mode: mode,
          fan: f,
          mist: m,
          reason: reason,
          updatedAt: simTime,
          updatedBy: 'user',
        );
        if (mode == ControlMode.smart) _smartControl(h, _simMs, force: true);
        _addEvent(h, EventType.control, '${h.name}: ${mode.name} mode',
            'Fan ${h.controls.fan ? 'on' : 'off'}, mist ${h.controls.mist ? 'on' : 'off'}.');
        if (h.reading != null) _assemble(h, live: true, drawNoise: false);
        _publish();
        return h.controls;
      });

  @override
  Future<Snapshot> claim({
    required String deviceId,
    required String claimCode,
    required String name,
    required String room,
  }) =>
      _guard(() {
        if (!RegExp(r'^[A-Za-z0-9_-]{3,40}$').hasMatch(deviceId)) {
          throw const ApiException('INVALID_INPUT', 'Device ID looks wrong',
              details: [
                {'field': 'device_id', 'reason': 'invalid format'}
              ]);
        }
        if (claimCode.trim().length < 4) {
          throw const ApiException('INVALID_INPUT', 'Claim code looks wrong',
              details: [
                {'field': 'claim_code', 'reason': 'too short'}
              ]);
        }
        _validateNameRoom(name, room);
        if (_homes.any((h) => h.id == deviceId)) {
          throw const ApiException('CONFLICT', 'This device is already claimed');
        }
        final h = _addHome(deviceId, name.trim(), room);
        _members[deviceId] = [const Member(uid: _me, role: Role.owner)];
        _publish();
        return _snapshot(h);
      });

  static const _rooms = {'bedroom', 'living', 'kitchen', 'office', 'other'};

  void _validateNameRoom(String? name, String? room) {
    if (name != null && (name.trim().isEmpty || name.trim().length > 40)) {
      throw const ApiException('INVALID_INPUT', 'Name must be 1-40 characters',
          details: [
            {'field': 'name', 'reason': 'length'}
          ]);
    }
    if (room != null && !_rooms.contains(room)) {
      throw const ApiException('INVALID_INPUT', 'Unknown room type',
          details: [
            {'field': 'room', 'reason': 'unknown'}
          ]);
    }
  }

  @override
  Future<ShareCode> share(String id) => _guard(() {
        _requireOwner(_find(id));
        const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
        final r = Random(seed * 31 + _codes.length + 1);
        final code = String.fromCharCodes(
            List.generate(8, (_) => alphabet.codeUnitAt(r.nextInt(alphabet.length))));
        final exp = simTime.add(const Duration(minutes: 10));
        _codes[code] = (id, exp);
        return ShareCode(code: code, expiresAt: exp);
      });

  @override
  Future<Snapshot> join(String code) => _guard(() {
        final key = code.trim().toUpperCase();
        final entry = _codes.remove(key);
        if (entry == null || !entry.$2.isAfter(simTime)) {
          throw const ApiException('NOT_FOUND', 'That code is invalid or has expired');
        }
        return _snapshot(_find(entry.$1));
      });

  @override
  Future<List<Member>> members(String id) => _guard(() {
        _requireOwner(_find(id));
        return List.unmodifiable(_members[id] ?? const <Member>[]);
      });

  @override
  Future<void> removeMember(String id, String uid) => _guard(() {
        _requireOwner(_find(id));
        final list = _members[id] ?? [];
        final i = list.indexWhere((m) => m.uid == uid);
        if (i < 0) throw const ApiException('NOT_FOUND', 'Member not found');
        if (list[i].role == Role.owner) {
          throw const ApiException('FORBIDDEN', 'The owner cannot be removed');
        }
        list.removeAt(i);
      });

  @override
  Future<Snapshot> rename(String id, {String? name, String? room}) => _guard(() {
        final h = _find(id);
        _requireOwner(h);
        _validateNameRoom(name, room);
        if (name != null) h.name = name.trim();
        if (room != null) h.room = room;
        _publish();
        return _snapshot(h);
      });

  @override
  Future<void> remove(String id) => _guard(() {
        final h = _find(id);
        _homes.remove(h);
        _members.remove(id);
        _codes.removeWhere((_, v) => v.$1 == id);
        _publish();
      });

  @override
  Future<AlertPrefs> getAlerts() => _guard(() => _alerts);

  @override
  Future<AlertPrefs> putAlerts(AlertPrefs prefs) => _guard(() {
        if (prefs.aqiThreshold < 0 || prefs.aqiThreshold > 500) {
          throw const ApiException('INVALID_INPUT', 'Threshold must be 0-500');
        }
        return _alerts = prefs;
      });

  @override
  Future<List<AppEvent>> events({int limit = 50}) =>
      _guard(() => List.unmodifiable(_events.take(limit)));

  // ------------------------------------------------------------- simulation

  _Home _addHome(String id, String name, String room, {double smoke = 0}) {
    final (v, ach, pen) = switch (room) {
      'bedroom' => (35.0, 0.7, 0.55),
      'kitchen' => (30.0, 1.6, 0.8),
      'living' => (60.0, 1.1, 0.7),
      'office' => (40.0, 0.9, 0.65),
      _ => (45.0, 1.0, 0.65),
    };
    final h = _Home(
      id: id,
      name: name,
      room: room,
      volume: v,
      ach: ach,
      pen: pen,
      smoke: smoke,
      rng: Random(seed * 7919 + _homes.length * 131 + id.codeUnits.fold<int>(0, (a, b) => (a * 31 + b) % 1000)),
      controls: Controls(
        mode: ControlMode.smart,
        fan: false,
        mist: false,
        reason: 'Air is clean',
        updatedAt: simTime,
        updatedBy: 'auto',
      ),
    );
    _homes.add(h);
    // Cheap 7-day back-history at 5 minute steps.
    for (var t = _simMs - 7 * _day; t < _simMs; t += _bucketMs) {
      _step(h, t, 300);
    }
    _assemble(h, live: false);
    _events.sort((a, b) => b.ts.compareTo(a.ts));
    return h;
  }

  void _liveStep() {
    for (final h in _homes) {
      _step(h, _simMs, _liveStepSec);
      _assemble(h, live: true);
    }
    _simMs += _liveStepSec * 1000;
    // Keep a bounded event log.
    if (_events.length > 200) _events.removeRange(200, _events.length);
  }

  // Household events for a local day (shared by all homes).
  List<_Ev> _dayEvents(int day) => _evCache.putIfAbsent(day, () {
        final r = Random(seed * 1000003 + day);
        final start = day * _day - _istOffset;
        int at(double h) => start + (h * _hour).round();
        int mins(int lo, int span) => (lo + r.nextInt(span)) * _min;
        final list = <_Ev>[];
        var s = at(7.0 + r.nextDouble());
        list.add(_Ev('cooking', s, s + mins(25, 20), 0.8 + 0.5 * r.nextDouble()));
        s = at(12.0 + 0.5 * r.nextDouble());
        list.add(_Ev('cooking', s, s + mins(20, 15), 0.7 + 0.5 * r.nextDouble()));
        s = at(19.0 + r.nextDouble() - 0.4);
        list.add(_Ev('cooking', s, s + mins(35, 20), 1.0 + 0.5 * r.nextDouble()));
        s = at(18.8 + 0.5 * r.nextDouble());
        list.add(_Ev('smoke', s, s + mins(15, 10), 0.5 + 0.4 * r.nextDouble()));
        if (r.nextDouble() < 0.5) {
          s = at(10.0 + 2 * r.nextDouble());
          list.add(_Ev('dust', s, s + 15 * _min, 0.6 + 0.5 * r.nextDouble()));
        }
        return list;
      });

  static double _g(double h, double mu, double sigma) {
    final d = ((h - mu + 12) % 24) - 12;
    return exp(-d * d / (2 * sigma * sigma));
  }

  static double _sig(double x) => 1 / (1 + exp(-x));

  static double _box(double h, double a, double b, [double s = 0.4]) {
    if (a <= b) return _sig((h - a) / s) * _sig((b - h) / s);
    return 1 - _box(h, b, a, s);
  }

  double _localHour(int ms) => (((ms + _istOffset) % _day) / _hour);
  int _dayIndex(int ms) => ((ms + _istOffset) / _day).floor();

  /// Outdoor PM2.5 and PM10 (ug/m3). Winter Mumbai: ~25-140, evening peaks.
  (double, double) _outdoor(int ms) {
    final h = _localHour(ms);
    final u = Random(seed * 104729 + _dayIndex(ms)).nextDouble();
    final m = 0.6 + 1.7 * u * u; // daily pollution load
    final slow = 3 * sin(ms / (47 * _min)) + 2 * sin(ms / (13 * _min));
    final pm25 = (m * (24 + 26 * _g(h, 21.5, 3) + 10 * _g(h, 9, 1.8) + 8 * _g(h, 18.5, 1.3)) + slow)
        .clamp(25.0, 140.0);
    return (pm25, 1.7 * pm25 + 12);
  }

  double _persons(_Home h, double hr) => switch (h.room) {
        'bedroom' => 2 * _box(hr, 22.5, 6.5),
        'living' => 0.6 + 2.2 * _g(hr, 20.5, 2.2),
        'kitchen' =>
          0.2 + _g(hr, 8, 0.8) + _g(hr, 12.8, 0.7) + 1.2 * _g(hr, 19.8, 1.0),
        'office' => _box(hr, 10, 18),
        _ => 0.5 * _box(hr, 8, 22),
      };

  _Src _sources(_Home h, int t) {
    final s = _Src();
    var best = 0.0;
    void add(_Ev e) {
      if (t < e.startMs || t >= e.endMs) return;
      final rate = _rates[e.kind]!;
      final f = e.manual ? 1.0 : (_roomFactor[e.kind]![h.room] ?? 0.3);
      final ramp = min(min(1.0, (t - e.startMs) / (3 * _min)), min(1.0, (e.endMs - t) / (5 * _min)));
      final k = e.intensity * f * ramp;
      s.pm25 += rate.pm25 * k;
      s.pm10 += rate.pm10 * k;
      s.co2 += rate.co2 * k;
      s.voc += rate.voc * k;
      s.hum += rate.hum * k;
      if (rate.pm25 * k > best) {
        best = rate.pm25 * k;
        s.kind = e.kind;
        s.domStartMs = e.startMs;
      }
    }

    final d = _dayIndex(t);
    for (final e in _dayEvents(d)) {
      add(e);
    }
    for (final e in h.manual) {
      add(e);
    }
    if (h.smoke > 0) {
      final k = h.smoke * (1 + 0.22 * sin(t / (19 * _min)) + 0.10 * sin(t / (7 * _min)));
      s.pm25 += k;
      s.pm10 += k * 1.25;
      s.co2 += 260;
      s.voc += 300;
      if (k > best) {
        best = k;
        s.kind = 'smoke';
        s.domStartMs = t - 30 * _min;
      }
    }
    s.domShare = s.pm25 > 0 ? best / s.pm25 : 0;
    return s;
  }

  double _windowBoost(_Home h, double hr) =>
      (h.room == 'kitchen' || h.room == 'living') ? 0.5 * _box(hr, 7, 18) : 0.0;

  static double _relax(double c, double target, double k, double dtH) =>
      target + (c - target) * exp(-k * dtH);

  /// One mass-balance step of [dtSec] starting at [t].
  void _step(_Home h, int t, int dtSec) {
    final dtH = dtSec / 3600;
    final mid = t + dtSec * 500;
    final hr = _localHour(mid);
    final (o25, o10) = _outdoor(mid);
    final src = _sources(h, mid);
    final ach = h.ach * (1 + _windowBoost(h, hr));
    final clean = (h.controls.fan ? _cadrFanOn : 0) / h.volume;

    var k = ach + 0.25 + clean;
    h.pm25 = _relax(h.pm25, (h.pen * ach * o25 + src.pm25) / k, k, dtH);
    k = ach + 0.5 + clean;
    h.pm10 = _relax(h.pm10, (h.pen * 0.8 * ach * o10 + src.pm10) / k, k, dtH);
    final gen = _persons(h, hr) * 18000 / h.volume + src.co2;
    h.co2 = _relax(h.co2, (ach * 420 + gen) / ach, ach, dtH);
    k = ach + 0.3 + 0.15 * clean;
    h.voc = _relax(h.voc, src.voc / k, k, dtH);

    final tempT = 26.5 + 3.2 * sin(2 * pi * (hr - 9.5) / 24);
    h.temp = _relax(h.temp, tempT, 1 / 1.5, dtH);
    final humT = 66 - 9 * sin(2 * pi * (hr - 9.5) / 24) + 0.7 * src.hum;
    // Mist adds humidity slowly (about 6 %RH per hour).
    h.hum = (_relax(h.hum, humT, 1 / 0.7, dtH) + (h.controls.mist ? 6 * dtH : 0)).clamp(25.0, 95.0);

    final tEnd = t + dtSec * 1000;
    // Sensor reading with noise.
    double n() => _gauss(h.rng);
    final pm25 = max(0.0, h.pm25 * (1 + 0.035 * n()) + 0.6 * n());
    final pm10 = max(pm25, h.pm10 * (1 + 0.035 * n()) + 0.9 * n());
    final pm1 = max(0.0, pm25 * 0.72 + 0.4 * n());
    final co2 = max(400.0, h.co2 + 8 * n());
    final temp = h.temp + 0.15 * n();
    final hum = (h.hum + 0.6 * n()).clamp(0.0, 100.0);
    final gas = (1200 + 5 * h.voc + 12 * n()).round().clamp(0, 4095);
    h.reading = Reading(
      ts: DateTime.fromMillisecondsSinceEpoch(tEnd, isUtc: true),
      pm1: _r1(pm1),
      pm25: _r1(pm25),
      pm10: _r1(pm10),
      temperatureC: _r1(temp),
      humidityPct: _r1(hum),
      co2Ppm: co2.round(),
      gasRaw: gas,
    );
    h.lastSeen = h.reading!.ts;

    // 5-minute history bucket.
    h.aPm25 += pm25;
    h.aPm10 += pm10;
    h.aCo2 += co2;
    h.aTemp += temp;
    h.aHum += hum;
    h.aN++;
    if (tEnd % _bucketMs == 0) _flushBucket(h, tEnd);

    _smartControl(h, tEnd);
    _detectAlerts(h, tEnd, pm25, pm10);
  }

  void _flushBucket(_Home h, int tEnd) {
    final c = h.aN;
    final pm25 = h.aPm25 / c, pm10 = h.aPm10 / c;
    h.hist.add(HistoryPoint(
      ts: DateTime.fromMillisecondsSinceEpoch(tEnd, isUtc: true),
      pm25: _r1(pm25),
      pm10: _r1(pm10),
      aqi: naqi(pm25, pm10).value,
      co2Ppm: (h.aCo2 / c).roundToDouble(),
      temperatureC: _r1(h.aTemp / c),
      humidityPct: _r1(h.aHum / c),
    ));
    if (h.hist.length > 2016 + 12) h.hist.removeAt(0);
    h.aPm25 = h.aPm10 = h.aCo2 = h.aTemp = h.aHum = 0;
    h.aN = 0;
  }

  /// SMART: fan on when PM2.5 > 30 or the 30 min forecast > 45, off below 22
  /// (hysteresis); mist only when humidity is under 40 (off again at 45).
  void _smartControl(_Home h, int tEnd, {bool force = false}) {
    if (h.controls.mode != ControlMode.smart) return;
    final pm = h.reading?.pm25 ?? h.pm25;
    final hum = h.reading?.humidityPct ?? h.hum;
    final f30 = h.forecast != null && h.forecast!.points.length > 1 ? h.forecast!.points[1].pm25 : pm;
    final rising = pm > h.pmSlow * 1.25 + 3;
    h.pmSlow += (pm - h.pmSlow) * 0.08;
    var fan = h.controls.fan;
    if (pm > 30 || f30 > 45) {
      fan = true;
    } else if (pm < 22) {
      fan = false;
    }
    var mist = h.controls.mist;
    if (hum < 40) {
      mist = true;
    } else if (hum >= 45) {
      mist = false;
    }
    final reason = !fan
        ? 'Air is clean'
        : rising
            ? 'PM2.5 is rising'
            : pm > 30
                ? 'Clearing high PM2.5'
                : 'Air is forecast to worsen';
    if (fan != h.controls.fan || mist != h.controls.mist || reason != h.controls.reason) {
      h.controls = Controls(
        mode: ControlMode.smart,
        fan: fan,
        mist: mist,
        reason: reason,
        updatedAt: DateTime.fromMillisecondsSinceEpoch(tEnd, isUtc: true),
        updatedBy: 'auto',
      );
    }
  }

  void _detectAlerts(_Home h, int tEnd, double pm25, double pm10) {
    final v = naqi(pm25, pm10).value;
    final th = _alerts.aqiThreshold;
    if (v >= th && !h.aqiHigh) {
      h.aqiHigh = true;
      if (_alerts.enabled) {
        _addEvent(h, EventType.aqiHigh, '${h.name}: air quality is ${AqiCategory.fromValue(v).label}',
            'AQI reached $v, above your alert level of $th.',
            tsMs: tEnd);
      }
    } else if (v < th - 10) {
      h.aqiHigh = false;
    }
  }

  void _addEvent(_Home h, EventType type, String title, String body, {int? tsMs}) {
    _events.insert(
      0,
      AppEvent(
        id: 'ev-${++_evSeq}',
        ts: DateTime.fromMillisecondsSinceEpoch(tsMs ?? _simMs, isUtc: true),
        deviceId: h.id,
        type: type,
        title: title,
        body: body,
      ),
    );
  }

  /// Build aqi, forecast and cause from the latest reading.
  void _assemble(_Home h, {required bool live, bool drawNoise = true}) {
    final r = h.reading;
    if (r == null) return;
    final tNow = r.ts.millisecondsSinceEpoch;
    final n = naqi(r.pm25, r.pm10);
    h.aqi = n.toAqi();
    h.forecast = _forecast(h, r, tNow);
    h.cause = _cause(h, r, tNow, drawNoise);
    if (live) {
      final high = h.forecast!.points.any((p) => p.aqi >= _alerts.aqiThreshold) &&
          n.value < _alerts.aqiThreshold;
      if (high && !h.forecastHigh) {
        h.forecastHigh = true;
        if (_alerts.enabled && _alerts.forecastWarnings) {
          _addEvent(h, EventType.forecastHigh, '${h.name}: air may get worse',
              'PM2.5 is forecast to pass your alert level within the hour.',
              tsMs: tNow);
        }
      } else if (!high) {
        h.forecastHigh = false;
      }
    }
  }

  /// Same physics run forward from the latest reading. Future events are
  /// unknown; a passing source is assumed to fade (20 min), a steady one stays.
  Forecast _forecast(_Home h, Reading r, int tNow) {
    final src = _sources(h, tNow);
    final clean = (h.controls.fan ? _cadrFanOn : 0) / h.volume;
    var c25 = r.pm25, c10 = r.pm10;
    final pts = <ForecastPoint>[];
    final th = _alerts.aqiThreshold;
    int? eta = naqi(r.pm25, r.pm10).value >= th ? 0 : null;
    for (var m = 1; m <= 60; m++) {
      final t = tNow + (m - 1) * _min + 30000;
      final hr = _localHour(t);
      final (o25, o10) = _outdoor(t);
      final ach = h.ach * (1 + _windowBoost(h, hr));
      final fade = exp(-m / 20);
      var k = ach + 0.25 + clean;
      c25 = _relax(c25, (h.pen * ach * o25 + (h.smoke + (src.pm25 - h.smoke) * fade)) / k, k, 1 / 60);
      k = ach + 0.5 + clean;
      c10 = _relax(c10, (h.pen * 0.8 * ach * o10 + (h.smoke * 1.25 + (src.pm10 - h.smoke * 1.25) * fade)) / k, k, 1 / 60);
      if (eta == null && naqi(c25, c10).value >= th) eta = m;
      if (m == 10 || m == 30 || m == 60) {
        final sigma = 2.0 + 0.06 * c25 * sqrt(m / 10);
        final lo = max(0.0, c25 - 1.28 * sigma), hi = c25 + 1.28 * sigma;
        pts.add(ForecastPoint(
          horizonMin: m,
          pm25: _r1(c25),
          pm25Low: _r1(lo),
          pm25High: _r1(hi),
          aqi: naqi(c25, c10).value,
        ));
      }
    }
    final p30 = pts[1].pm25;
    final trend = p30 > r.pm25 * 1.1 + 2
        ? Trend.rising
        : p30 < r.pm25 * 0.9 - 2
            ? Trend.falling
            : Trend.steady;
    return Forecast(
      generatedAt: r.ts,
      modelVersion: kDemoModelVersion,
      trainedOn: 'in-app simulator',
      trend: trend,
      points: pts,
      threshold: ForecastThreshold(aqi: th, etaMin: eta),
    );
  }

  Cause _cause(_Home h, Reading r, int tNow, bool drawNoise) {
    final src = _sources(h, tNow);
    final (o25, _) = _outdoor(tNow);
    var label = 'normal';
    var conf = 0.88;
    var why = 'Readings are steady';
    if (src.kind != null && src.pm25 > 5) {
      label = src.kind!;
      final elapsed = (tNow - src.domStartMs) / _min;
      final cap = label == 'dust' ? 0.85 : 0.93;
      conf = min(cap, 0.40 + 0.5 * (1 - exp(-elapsed / 3.0)));
      why = switch (label) {
        'cooking' => 'PM2.5 and CO2 rose together',
        'smoke' => 'Sharp PM2.5 rise with high gas readings',
        _ => 'Coarse particles (PM10) rose faster than PM2.5',
      };
    } else if (o25 > 80 && r.pm25 > 35) {
      label = 'outdoor';
      conf = 0.7;
      why = 'Outdoor air is polluted and indoor PM2.5 follows it';
    }
    if (drawNoise) conf = (conf + 0.02 * _gauss(h.rng)).clamp(0.3, 0.96);
    conf = (conf * 100).round() / 100;
    final others = ['normal', 'cooking', 'smoke', 'dust', 'outdoor']..remove(label);
    final w = {for (final o in others) o: o == 'normal' ? 2.0 : 1.0};
    final wsum = w.values.reduce((a, b) => a + b);
    final probs = <String, double>{
      for (final o in others) o: ((1 - conf) * w[o]! / wsum * 100).round() / 100,
      label: conf,
    };
    return Cause(
      label: CauseLabel.parse(label),
      confidence: conf,
      uncertain: conf < _confidenceThreshold,
      modelVersion: kDemoModelVersion,
      probabilities: Map.unmodifiable(probs),
      explanation: why,
    );
  }

  Snapshot _snapshot(_Home h) => Snapshot(
        deviceId: h.id,
        name: h.name,
        room: h.room,
        online: true,
        lastSeen: h.lastSeen,
        role: h.role,
        source: DataSource.simulator,
        reading: h.reading,
        aqi: h.aqi,
        forecast: h.forecast,
        cause: h.cause,
        controls: h.controls,
      );

  static double _gauss(Random r) {
    final u1 = 1 - r.nextDouble();
    final u2 = r.nextDouble();
    return sqrt(-2 * log(u1)) * cos(2 * pi * u2);
  }

  static double _r1(double v) => (v * 10).round() / 10;
}
