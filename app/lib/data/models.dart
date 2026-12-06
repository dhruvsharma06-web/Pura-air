/// Immutable models for CONTRACT v1.0. Parsing is strict about required
/// fields and types, tolerant of int/double, and unknown-safe for enums.
library;

import 'dart:convert';

import 'package:flutter/foundation.dart' show debugPrint;

/// Thrown when JSON does not match the contract.
class ModelParseException implements FormatException {
  ModelParseException(this.message, [this.path = '']);

  @override
  final String message;
  final String path;

  @override
  dynamic get source => null;
  @override
  int? get offset => null;

  @override
  String toString() => 'ModelParseException(${path.isEmpty ? '' : '$path: '}$message)';
}

// ---------------------------------------------------------------- helpers

String _p(String path, String key) => path.isEmpty ? key : '$path.$key';

Map<String, dynamic> _asMap(Object? v, String path) {
  if (v is Map<String, dynamic>) return v;
  if (v is Map) return v.map((k, val) => MapEntry(k.toString(), val));
  throw ModelParseException('expected object', path);
}

Object _req(Map<String, dynamic> j, String key, String path) {
  final v = j[key];
  if (v == null) throw ModelParseException('missing required field', _p(path, key));
  return v;
}

double _num(Object? v, String path) {
  if (v is num && v.isFinite) return v.toDouble();
  throw ModelParseException('expected number', path);
}

double _reqDouble(Map<String, dynamic> j, String key, String path) =>
    _num(_req(j, key, path), _p(path, key));

double? _optDouble(Map<String, dynamic> j, String key, String path) {
  final v = j[key];
  return v == null ? null : _num(v, _p(path, key));
}

int _int(Object? v, String path) {
  if (v is int) return v;
  if (v is num && v.isFinite) return v.round();
  throw ModelParseException('expected integer', path);
}

int _reqInt(Map<String, dynamic> j, String key, String path) =>
    _int(_req(j, key, path), _p(path, key));

int? _optInt(Map<String, dynamic> j, String key, String path) {
  final v = j[key];
  return v == null ? null : _int(v, _p(path, key));
}

String _reqStr(Map<String, dynamic> j, String key, String path) {
  final v = _req(j, key, path);
  if (v is String) return v;
  throw ModelParseException('expected string', _p(path, key));
}

String? _optStr(Map<String, dynamic> j, String key, String path) {
  final v = j[key];
  if (v == null) return null;
  if (v is String) return v;
  throw ModelParseException('expected string', _p(path, key));
}

bool _reqBool(Map<String, dynamic> j, String key, String path) {
  final v = _req(j, key, path);
  if (v is bool) return v;
  throw ModelParseException('expected boolean', _p(path, key));
}

DateTime _dt(Object? v, String path) {
  if (v is String) {
    final d = DateTime.tryParse(v);
    if (d != null) return d.toUtc();
  }
  throw ModelParseException('expected ISO 8601 timestamp', path);
}

DateTime _reqDt(Map<String, dynamic> j, String key, String path) =>
    _dt(_req(j, key, path), _p(path, key));

DateTime? _optDt(Map<String, dynamic> j, String key, String path) {
  final v = j[key];
  return v == null ? null : _dt(v, _p(path, key));
}

List<Map<String, dynamic>> _reqList(Map<String, dynamic> j, String key, String path) {
  final v = _req(j, key, path);
  if (v is! List) throw ModelParseException('expected array', _p(path, key));
  return [
    for (var i = 0; i < v.length; i++) _asMap(v[i], '${_p(path, key)}[$i]'),
  ];
}

String _iso(DateTime d) => d.toUtc().toIso8601String();

bool _deepEq(Object? a, Object? b) => jsonEncode(a) == jsonEncode(b);

/// Value equality based on the canonical JSON form.
abstract class _Value {
  const _Value();
  Map<String, dynamic> toJson();

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      (other.runtimeType == runtimeType && _deepEq(toJson(), (other as _Value).toJson()));

  @override
  int get hashCode => Object.hash(runtimeType, jsonEncode(toJson()));

  @override
  String toString() => '$runtimeType(${jsonEncode(toJson())})';
}

// ------------------------------------------------------------------ enums

enum Role {
  owner,
  member,
  unknown;

  static Role parse(Object? v) => switch (v) {
        'owner' => owner,
        'member' => member,
        _ => unknown,
      };
  String get wire => name;
}

enum DataSource {
  device,
  simulator,
  unknown;

  static DataSource parse(Object? v) => switch (v) {
        'device' => device,
        'simulator' => simulator,
        _ => unknown,
      };
  String get wire => name;
}

enum Trend {
  rising,
  steady,
  falling,
  unknown;

  static Trend parse(Object? v) => switch (v) {
        'rising' => rising,
        'steady' => steady,
        'falling' => falling,
        _ => unknown,
      };
  String get wire => name;
}

enum CauseLabel {
  normal,
  cooking,
  smoke,
  dust,
  outdoor,
  unknown;

  static CauseLabel parse(Object? v) => switch (v) {
        'normal' => normal,
        'cooking' => cooking,
        'smoke' => smoke,
        'dust' => dust,
        'outdoor' => outdoor,
        _ => unknown,
      };
  String get wire => name;
}

enum ControlMode {
  smart,
  eco,
  power,
  manual;

  /// Unknown values fall back to [smart] (the safe default).
  static ControlMode parse(Object? v) => switch (v) {
        'ECO' => eco,
        'POWER' => power,
        'MANUAL' => manual,
        _ => smart,
      };
  String get wire => name.toUpperCase();
}

enum AqiCategory {
  good('Good'),
  satisfactory('Satisfactory'),
  moderate('Moderate'),
  poor('Poor'),
  veryPoor('Very Poor'),
  severe('Severe'),
  unknown('Unknown');

  const AqiCategory(this.label);
  final String label;

  static AqiCategory parse(Object? v) {
    for (final c in values) {
      if (c.label == v) return c;
    }
    return unknown;
  }

  /// Category for an AQI value per the contract (0-50, 51-100, ...).
  static AqiCategory fromValue(int v) {
    if (v <= 50) return good;
    if (v <= 100) return satisfactory;
    if (v <= 200) return moderate;
    if (v <= 300) return poor;
    if (v <= 400) return veryPoor;
    return severe;
  }
}

enum EventType {
  aqiHigh('aqi_high'),
  forecastHigh('forecast_high'),
  offline('offline'),
  control('control'),
  unknown('unknown');

  const EventType(this.wire);
  final String wire;

  static EventType parse(Object? v) {
    for (final t in values) {
      if (t.wire == v) return t;
    }
    return unknown;
  }
}

enum HistoryRange {
  hour('1h'),
  day('24h'),
  week('7d');

  const HistoryRange(this.wire);
  final String wire;

  static HistoryRange parse(Object? v) {
    for (final r in values) {
      if (r.wire == v) return r;
    }
    throw ModelParseException('unknown range', 'range');
  }
}

// ----------------------------------------------------------------- models

class Reading extends _Value {
  const Reading({
    required this.ts,
    required this.pm25,
    required this.pm10,
    this.pm1,
    this.temperatureC,
    this.humidityPct,
    this.co2Ppm,
    this.gasRaw,
  });

  final DateTime ts;
  final double pm25;
  final double pm10;
  final double? pm1;
  final double? temperatureC;
  final double? humidityPct;
  final int? co2Ppm;
  final int? gasRaw;

  factory Reading.fromJson(Object? json, [String path = 'reading']) {
    final j = _asMap(json, path);
    return Reading(
      ts: _reqDt(j, 'ts', path),
      pm25: _reqDouble(j, 'pm25', path),
      pm10: _reqDouble(j, 'pm10', path),
      pm1: _optDouble(j, 'pm1', path),
      temperatureC: _optDouble(j, 'temperature_c', path),
      humidityPct: _optDouble(j, 'humidity_pct', path),
      co2Ppm: _optInt(j, 'co2_ppm', path),
      gasRaw: _optInt(j, 'gas_raw', path),
    );
  }

  @override
  Map<String, dynamic> toJson() => {
        'ts': _iso(ts),
        'pm1': pm1,
        'pm25': pm25,
        'pm10': pm10,
        'temperature_c': temperatureC,
        'humidity_pct': humidityPct,
        'co2_ppm': co2Ppm,
        'gas_raw': gasRaw,
      };
}

class Aqi extends _Value {
  const Aqi({
    required this.value,
    required this.category,
    required this.dominant,
    this.scale = 'IN-NAQI',
    this.basis = 'instant',
  });

  final int value;
  final AqiCategory category;

  /// 'pm25' or 'pm10'.
  final String dominant;
  final String scale;
  final String basis;

  factory Aqi.fromJson(Object? json, [String path = 'aqi']) {
    final j = _asMap(json, path);
    return Aqi(
      value: _reqInt(j, 'value', path),
      category: AqiCategory.parse(_reqStr(j, 'category', path)),
      dominant: _reqStr(j, 'dominant', path),
      scale: _optStr(j, 'scale', path) ?? 'IN-NAQI',
      basis: _optStr(j, 'basis', path) ?? 'instant',
    );
  }

  @override
  Map<String, dynamic> toJson() => {
        'value': value,
        'category': category.label,
        'dominant': dominant,
        'scale': scale,
        'basis': basis,
      };
}

class ForecastPoint extends _Value {
  const ForecastPoint({
    required this.horizonMin,
    required this.pm25,
    required this.pm25Low,
    required this.pm25High,
    required this.aqi,
  });

  final int horizonMin;
  final double pm25;
  final double pm25Low;
  final double pm25High;
  final int aqi;

  factory ForecastPoint.fromJson(Object? json, [String path = 'point']) {
    final j = _asMap(json, path);
    return ForecastPoint(
      horizonMin: _reqInt(j, 'horizon_min', path),
      pm25: _reqDouble(j, 'pm25', path),
      pm25Low: _reqDouble(j, 'pm25_low', path),
      pm25High: _reqDouble(j, 'pm25_high', path),
      aqi: _reqInt(j, 'aqi', path),
    );
  }

  @override
  Map<String, dynamic> toJson() => {
        'horizon_min': horizonMin,
        'pm25': pm25,
        'pm25_low': pm25Low,
        'pm25_high': pm25High,
        'aqi': aqi,
      };
}

class ForecastThreshold extends _Value {
  const ForecastThreshold({required this.aqi, this.etaMin});

  /// The owner's alert AQI.
  final int aqi;

  /// Minutes until the median path crosses [aqi]; null = not within 60 min; 0 = already above.
  final int? etaMin;

  factory ForecastThreshold.fromJson(Object? json, [String path = 'threshold']) {
    final j = _asMap(json, path);
    return ForecastThreshold(aqi: _reqInt(j, 'aqi', path), etaMin: _optInt(j, 'eta_min', path));
  }

  @override
  Map<String, dynamic> toJson() => {'aqi': aqi, 'eta_min': etaMin};
}

class Forecast extends _Value {
  const Forecast({
    required this.generatedAt,
    required this.modelVersion,
    required this.trend,
    required this.points,
    this.trainedOn,
    this.threshold,
  });

  final DateTime generatedAt;
  final String modelVersion;
  final String? trainedOn;
  final Trend trend;
  final List<ForecastPoint> points;
  final ForecastThreshold? threshold;

  factory Forecast.fromJson(Object? json, [String path = 'forecast']) {
    final j = _asMap(json, path);
    final pts = _reqList(j, 'points', path);
    return Forecast(
      generatedAt: _reqDt(j, 'generated_at', path),
      modelVersion: _reqStr(j, 'model_version', path),
      trainedOn: _optStr(j, 'trained_on', path),
      trend: Trend.parse(_reqStr(j, 'trend', path)),
      threshold: j['threshold'] == null
          ? null
          : ForecastThreshold.fromJson(j['threshold'], _p(path, 'threshold')),
      points: List.unmodifiable([
        for (var i = 0; i < pts.length; i++) ForecastPoint.fromJson(pts[i], '$path.points[$i]'),
      ]),
    );
  }

  @override
  Map<String, dynamic> toJson() => {
        'generated_at': _iso(generatedAt),
        'model_version': modelVersion,
        'trained_on': trainedOn,
        'trend': trend.wire,
        'threshold': threshold?.toJson(),
        'points': [for (final p in points) p.toJson()],
      };
}

class Cause extends _Value {
  const Cause({
    required this.label,
    required this.confidence,
    required this.uncertain,
    required this.modelVersion,
    required this.probabilities,
    this.explanation,
  });

  final CauseLabel label;
  final double confidence;

  /// When true the UI shows "Not sure yet".
  final bool uncertain;
  final String modelVersion;
  final Map<String, double> probabilities;
  final String? explanation;

  factory Cause.fromJson(Object? json, [String path = 'cause']) {
    final j = _asMap(json, path);
    final probs = _asMap(_req(j, 'probabilities', path), '$path.probabilities');
    return Cause(
      label: CauseLabel.parse(_reqStr(j, 'label', path)),
      confidence: _reqDouble(j, 'confidence', path),
      uncertain: _reqBool(j, 'uncertain', path),
      modelVersion: _reqStr(j, 'model_version', path),
      probabilities: Map.unmodifiable({
        for (final e in probs.entries) e.key: _num(e.value, '$path.probabilities.${e.key}'),
      }),
      explanation: _optStr(j, 'explanation', path),
    );
  }

  @override
  Map<String, dynamic> toJson() => {
        'label': label.wire,
        'confidence': confidence,
        'uncertain': uncertain,
        'model_version': modelVersion,
        'probabilities': probabilities,
        'explanation': explanation,
      };
}

class Controls extends _Value {
  const Controls({
    required this.mode,
    required this.fan,
    required this.mist,
    this.reason,
    this.updatedAt,
    this.updatedBy,
  });

  final ControlMode mode;

  final bool fan;
  final bool mist;
  final String? reason;
  final DateTime? updatedAt;

  /// 'auto', 'user' or 'device'.
  final String? updatedBy;

  factory Controls.fromJson(Object? json, [String path = 'controls']) {
    final j = _asMap(json, path);
    return Controls(
      mode: ControlMode.parse(_reqStr(j, 'mode', path)),
      fan: _reqBool(j, 'fan', path),
      mist: _reqBool(j, 'mist', path),
      reason: _optStr(j, 'reason', path),
      updatedAt: _optDt(j, 'updated_at', path),
      updatedBy: _optStr(j, 'updated_by', path),
    );
  }

  Controls copyWith({
    ControlMode? mode,
    bool? fan,
    bool? mist,
    String? reason,
    DateTime? updatedAt,
    String? updatedBy,
  }) =>
      Controls(
        mode: mode ?? this.mode,
        fan: fan ?? this.fan,
        mist: mist ?? this.mist,
        reason: reason ?? this.reason,
        updatedAt: updatedAt ?? this.updatedAt,
        updatedBy: updatedBy ?? this.updatedBy,
      );

  /// Body for `PUT /devices/{id}/controls`.
  /// fan and mist are only sent for MANUAL.
  Map<String, dynamic> toWriteJson() => {
        'mode': mode.wire,
        if (mode == ControlMode.manual) ...{'fan': fan, 'mist': mist},
      };

  @override
  Map<String, dynamic> toJson() => {
        'mode': mode.wire,
        'fan': fan,
        'mist': mist,
        'reason': reason,
        'updated_at': updatedAt == null ? null : _iso(updatedAt!),
        'updated_by': updatedBy,
      };
}

/// Relay state the purifier itself reports (real devices only). It can differ
/// from [Controls], which is what was asked for, until the device applies it.
class Reported extends _Value {
  const Reported({required this.fan, required this.mist, required this.at, this.mode});

  final bool fan;
  final bool mist;

  /// The mode the device's own screen shows: ECO, POWER or SMART, if known.
  final String? mode;

  /// Server time when the device last reported this.
  final DateTime at;

  factory Reported.fromJson(Object? json, [String path = 'reported']) {
    final j = _asMap(json, path);
    return Reported(
      fan: _reqBool(j, 'fan', path),
      mist: _reqBool(j, 'mist', path),
      mode: _optStr(j, 'mode', path),
      at: _reqDt(j, 'at', path),
    );
  }

  /// True when the device runs the relays the way [c] asks.
  bool matches(Controls c) => fan == c.fan && mist == c.mist;

  @override
  Map<String, dynamic> toJson() => {'fan': fan, 'mist': mist, 'mode': mode, 'at': _iso(at)};
}

class Snapshot extends _Value {
  const Snapshot({
    required this.deviceId,
    required this.name,
    required this.room,
    required this.online,
    required this.role,
    required this.source,
    required this.controls,
    this.lastSeen,
    this.reading,
    this.aqi,
    this.forecast,
    this.cause,
    this.reported,
  });

  final String deviceId;
  final String name;
  final String room;
  final bool online;
  final DateTime? lastSeen;
  final Role role;
  final DataSource source;
  final Reading? reading;
  final Aqi? aqi;
  final Forecast? forecast;
  final Cause? cause;
  final Controls controls;

  /// What the hardware says its relays are doing; null for simulators.
  final Reported? reported;

  /// The device's own report, only while it is online.
  Reported? get liveReport => online ? reported : null;

  /// Whether the fan and mist are really running: the device's own report
  /// when there is one, otherwise what was asked for.
  bool get fanNow => liveReport?.fan ?? controls.fan;
  bool get mistNow => liveReport?.mist ?? controls.mist;

  /// The mode the unit must run for [controls]: Manual is Smart on the unit,
  /// with the chosen fan and mist sent as its Smart decision.
  String get unitModeWanted =>
      controls.mode == ControlMode.manual ? 'SMART' : controls.mode.wire;

  /// The mode to highlight. The mode is shared with the unit both ways
  /// (RTDB state/mode): a tap reaches the unit in about 3 s and a press on
  /// the unit's screen comes back the same way, so the stored mode is the
  /// unit's mode and the tile can switch at once.
  ControlMode get modeNow => controls.mode;

  /// True while the device reports a mode or relays that differ from what was
  /// asked.
  bool get awaitingDevice {
    final r = liveReport;
    if (r == null) return false;
    return !r.matches(controls) || (r.mode != null && r.mode != unitModeWanted);
  }

  factory Snapshot.fromJson(Object? json, [String path = 'snapshot']) {
    final j = _asMap(json, path);
    return Snapshot(
      deviceId: _reqStr(j, 'device_id', path),
      name: _reqStr(j, 'name', path),
      room: _reqStr(j, 'room', path),
      online: _reqBool(j, 'online', path),
      lastSeen: _optDt(j, 'last_seen', path),
      role: Role.parse(_reqStr(j, 'role', path)),
      source: DataSource.parse(_reqStr(j, 'source', path)),
      reading: j['reading'] == null ? null : Reading.fromJson(j['reading'], _p(path, 'reading')),
      aqi: j['aqi'] == null ? null : Aqi.fromJson(j['aqi'], _p(path, 'aqi')),
      forecast:
          j['forecast'] == null ? null : Forecast.fromJson(j['forecast'], _p(path, 'forecast')),
      cause: j['cause'] == null ? null : Cause.fromJson(j['cause'], _p(path, 'cause')),
      controls: Controls.fromJson(_req(j, 'controls', path), _p(path, 'controls')),
      reported: j['reported'] == null ? null : Reported.fromJson(j['reported'], _p(path, 'reported')),
    );
  }

  Snapshot copyWith({Controls? controls, String? name, String? room}) => Snapshot(
        deviceId: deviceId,
        name: name ?? this.name,
        room: room ?? this.room,
        online: online,
        lastSeen: lastSeen,
        role: role,
        source: source,
        reading: reading,
        aqi: aqi,
        forecast: forecast,
        cause: cause,
        controls: controls ?? this.controls,
        reported: reported,
      );

  @override
  Map<String, dynamic> toJson() => {
        'device_id': deviceId,
        'name': name,
        'room': room,
        'online': online,
        'last_seen': lastSeen == null ? null : _iso(lastSeen!),
        'role': role.wire,
        'source': source.wire,
        'reading': reading?.toJson(),
        'aqi': aqi?.toJson(),
        'forecast': forecast?.toJson(),
        'cause': cause?.toJson(),
        'controls': controls.toJson(),
        'reported': reported?.toJson(),
      };

  static List<Snapshot> listFromJson(Object? json) {
    final j = _asMap(json, 'response');
    final list = _reqList(j, 'devices', 'response');
    final out = <Snapshot>[];
    Object? firstError;
    for (var i = 0; i < list.length; i++) {
      try {
        out.add(Snapshot.fromJson(list[i], 'devices[$i]'));
      } catch (e) {
        firstError ??= e;
        debugPrint('Skipping bad device record devices[$i]: $e');
      }
    }
    if (out.isEmpty && list.isNotEmpty) {
      throw firstError!;
    }
    return List.unmodifiable(out);
  }
}

class HistoryPoint extends _Value {
  const HistoryPoint({
    required this.ts,
    required this.pm25,
    this.pm10,
    this.aqi,
    this.co2Ppm,
    this.temperatureC,
    this.humidityPct,
  });

  final DateTime ts;
  final double pm25;
  final double? pm10;
  final int? aqi;
  final double? co2Ppm;
  final double? temperatureC;
  final double? humidityPct;

  factory HistoryPoint.fromJson(Object? json, [String path = 'point']) {
    final j = _asMap(json, path);
    return HistoryPoint(
      ts: _reqDt(j, 'ts', path),
      pm25: _reqDouble(j, 'pm25', path),
      pm10: _optDouble(j, 'pm10', path),
      aqi: _optInt(j, 'aqi', path),
      co2Ppm: _optDouble(j, 'co2_ppm', path),
      temperatureC: _optDouble(j, 'temperature_c', path),
      humidityPct: _optDouble(j, 'humidity_pct', path),
    );
  }

  @override
  Map<String, dynamic> toJson() => {
        'ts': _iso(ts),
        'pm25': pm25,
        'pm10': pm10,
        'aqi': aqi,
        'co2_ppm': co2Ppm,
        'temperature_c': temperatureC,
        'humidity_pct': humidityPct,
      };
}

class History extends _Value {
  const History({required this.range, required this.bucketSeconds, required this.points});

  final HistoryRange range;
  final int bucketSeconds;
  final List<HistoryPoint> points;

  bool get isEmpty => points.isEmpty;

  factory History.fromJson(Object? json) {
    final j = _asMap(json, 'history');
    final pts = _reqList(j, 'points', 'history');
    return History(
      range: HistoryRange.parse(_reqStr(j, 'range', 'history')),
      bucketSeconds: _reqInt(j, 'bucket_s', 'history'),
      points: List.unmodifiable([
        for (var i = 0; i < pts.length; i++)
          // Empty buckets arrive with pm25: null; there is nothing to chart.
          if (pts[i]['pm25'] != null)
            HistoryPoint.fromJson(pts[i], 'points[$i]'),
      ]),
    );
  }

  @override
  Map<String, dynamic> toJson() => {
        'range': range.wire,
        'bucket_s': bucketSeconds,
        'points': [for (final p in points) p.toJson()],
      };
}

class AlertPrefs extends _Value {
  const AlertPrefs({
    required this.enabled,
    required this.aqiThreshold,
    required this.forecastWarnings,
    required this.offline,
  });

  static const defaults =
      AlertPrefs(enabled: true, aqiThreshold: 150, forecastWarnings: true, offline: true);

  final bool enabled;
  final int aqiThreshold;
  final bool forecastWarnings;
  final bool offline;

  factory AlertPrefs.fromJson(Object? json, [String path = 'alerts']) {
    final j = _asMap(json, path);
    return AlertPrefs(
      enabled: _reqBool(j, 'enabled', path),
      aqiThreshold: _reqInt(j, 'aqi_threshold', path),
      forecastWarnings: _reqBool(j, 'forecast_warnings', path),
      offline: _reqBool(j, 'offline', path),
    );
  }

  AlertPrefs copyWith({
    bool? enabled,
    int? aqiThreshold,
    bool? forecastWarnings,
    bool? offline,
  }) =>
      AlertPrefs(
        enabled: enabled ?? this.enabled,
        aqiThreshold: aqiThreshold ?? this.aqiThreshold,
        forecastWarnings: forecastWarnings ?? this.forecastWarnings,
        offline: offline ?? this.offline,
      );

  @override
  Map<String, dynamic> toJson() => {
        'enabled': enabled,
        'aqi_threshold': aqiThreshold,
        'forecast_warnings': forecastWarnings,
        'offline': offline,
      };
}

class AppEvent extends _Value {
  const AppEvent({
    required this.id,
    required this.ts,
    required this.deviceId,
    required this.type,
    required this.title,
    required this.body,
  });

  final String id;
  final DateTime ts;
  final String deviceId;
  final EventType type;
  final String title;
  final String body;

  factory AppEvent.fromJson(Object? json, [String path = 'event']) {
    final j = _asMap(json, path);
    return AppEvent(
      id: _reqStr(j, 'id', path),
      ts: _reqDt(j, 'ts', path),
      deviceId: _reqStr(j, 'device_id', path),
      type: EventType.parse(_reqStr(j, 'type', path)),
      title: _reqStr(j, 'title', path),
      body: _optStr(j, 'body', path) ?? '',
    );
  }

  static List<AppEvent> listFromJson(Object? json) {
    final j = _asMap(json, 'response');
    final list = _reqList(j, 'events', 'response');
    return List.unmodifiable([
      for (var i = 0; i < list.length; i++) AppEvent.fromJson(list[i], 'events[$i]'),
    ]);
  }

  @override
  Map<String, dynamic> toJson() => {
        'id': id,
        'ts': _iso(ts),
        'device_id': deviceId,
        'type': type.wire,
        'title': title,
        'body': body,
      };
}

class Member extends _Value {
  const Member({required this.uid, required this.role});

  final String uid;
  final Role role;

  factory Member.fromJson(Object? json, [String path = 'member']) {
    final j = _asMap(json, path);
    return Member(uid: _reqStr(j, 'uid', path), role: Role.parse(_reqStr(j, 'role', path)));
  }

  static List<Member> listFromJson(Object? json) {
    final j = _asMap(json, 'response');
    final list = _reqList(j, 'members', 'response');
    return List.unmodifiable([
      for (var i = 0; i < list.length; i++) Member.fromJson(list[i], 'members[$i]'),
    ]);
  }

  @override
  Map<String, dynamic> toJson() => {'uid': uid, 'role': role.wire};
}

/// Result of `POST /devices/{id}/share`.
class ShareCode extends _Value {
  const ShareCode({required this.code, required this.expiresAt});

  final String code;
  final DateTime expiresAt;

  factory ShareCode.fromJson(Object? json) {
    final j = _asMap(json, 'share');
    return ShareCode(code: _reqStr(j, 'code', 'share'), expiresAt: _reqDt(j, 'expires_at', 'share'));
  }

  @override
  Map<String, dynamic> toJson() => {'code': code, 'expires_at': _iso(expiresAt)};
}
