import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/models.dart';

const snapshotJson = '''
{
 "device_id":"PA-001","name":"Bedroom","room":"bedroom","online":true,"last_seen":"2026-12-02T17:00:00Z",
 "role":"owner","source":"device",
 "reading":{"ts":"2026-12-02T17:00:00Z","pm1":12.0,"pm25":34.2,"pm10":60,"temperature_c":28.4,"humidity_pct":63.0,"co2_ppm":720,"gas_raw":1840},
 "aqi":{"value":57,"category":"Satisfactory","dominant":"pm25","scale":"IN-NAQI","basis":"instant"},
 "forecast":{"generated_at":"2026-12-02T17:00:00Z","model_version":"fc-1.0.0","trained_on":"text","trend":"rising","threshold":{"aqi":150,"eta_min":14},
   "points":[{"horizon_min":10,"pm25":36.1,"pm25_low":30.0,"pm25_high":43.2,"aqi":60},
             {"horizon_min":30,"pm25":40,"pm25_low":30,"pm25_high":50,"aqi":70}]},
 "cause":{"label":"cooking","confidence":0.81,"uncertain":false,"model_version":"cz-1.0.0",
   "probabilities":{"normal":0.05,"cooking":0.81,"smoke":0.08,"dust":0.03,"outdoor":0.03},"explanation":"PM2.5 and CO2 rose together in 6 min"},
 "controls":{"mode":"SMART","fan":true,"mist":false,"reason":"PM2.5 is rising","updated_at":"2026-12-02T17:00:00Z","updated_by":"auto"}
}''';

Map<String, dynamic> base() => jsonDecode(snapshotJson) as Map<String, dynamic>;

void main() {
  test('parses the contract snapshot', () {
    final s = Snapshot.fromJson(base());
    expect(s.deviceId, 'PA-001');
    expect(s.role, Role.owner);
    expect(s.source, DataSource.device);
    expect(s.reading!.pm10, 60.0); // int tolerated
    expect(s.reading!.co2Ppm, 720);
    expect(s.aqi!.category, AqiCategory.satisfactory);
    expect(s.forecast!.trend, Trend.rising);
    expect(s.forecast!.points[1].pm25, 40.0);
    expect(s.forecast!.threshold!.etaMin, 14);
    expect(s.reading!.gasRaw, 1840);
    expect(s.cause!.label, CauseLabel.cooking);
    expect(s.controls.mode, ControlMode.smart);
    expect(s.lastSeen!.isUtc, isTrue);
  });

  test('round trip and value equality', () {
    final a = Snapshot.fromJson(base());
    final b = Snapshot.fromJson(jsonDecode(jsonEncode(a.toJson())));
    expect(b, a);
    expect(b.hashCode, a.hashCode);
    expect(a.copyWith(name: 'x') == a, isFalse);
  });

  test('null reading, aqi, forecast, cause and null sub-fields', () {
    final j = base()
      ..['reading'] = null
      ..['aqi'] = null
      ..['forecast'] = null
      ..['cause'] = null;
    final s = Snapshot.fromJson(j);
    expect(s.reading, isNull);
    expect(s.cause, isNull);

    final r = base();
    (r['reading'] as Map)
      ..['pm1'] = null
      ..['temperature_c'] = null
      ..['humidity_pct'] = null
      ..['co2_ppm'] = null
      ..['gas_raw'] = null;
    final s2 = Snapshot.fromJson(r);
    expect(s2.reading!.co2Ppm, isNull);
    expect(s2.reading!.pm25, 34.2);
  });

  test('rejects missing required fields and wrong types', () {
    for (final key in ['device_id', 'name', 'room', 'online', 'role', 'source', 'controls']) {
      final j = base()..remove(key);
      expect(() => Snapshot.fromJson(j), throwsA(isA<ModelParseException>()), reason: key);
    }
    final j = base();
    (j['reading'] as Map).remove('pm25');
    expect(() => Snapshot.fromJson(j), throwsA(isA<ModelParseException>()));
    final k = base();
    (k['reading'] as Map)['pm25'] = 'high';
    expect(() => Snapshot.fromJson(k), throwsA(isA<ModelParseException>()));
    final f = base();
    (f['controls'] as Map)['fan'] = 'yes';
    expect(() => Snapshot.fromJson(f), throwsA(isA<ModelParseException>()));
    expect(() => Snapshot.fromJson('nope'), throwsA(isA<ModelParseException>()));
  });

  test('unknown enum values are safe', () {
    final j = base()
      ..['role'] = 'admin'
      ..['source'] = 'cloud';
    (j['cause'] as Map)['label'] = 'volcano';
    (j['forecast'] as Map)['trend'] = 'sideways';
    (j['aqi'] as Map)['category'] = 'Fine';
    final s = Snapshot.fromJson(j);
    expect(s.role, Role.unknown);
    expect(s.source, DataSource.unknown);
    expect(s.cause!.label, CauseLabel.unknown);
    expect(s.forecast!.trend, Trend.unknown);
    expect(s.aqi!.category, AqiCategory.unknown);
    expect(EventType.parse('weird'), EventType.unknown);
  });

  test('history, alerts, events, members, share', () {
    final h = History.fromJson({
      'range': '24h',
      'bucket_s': 300,
      'points': [
        {'ts': '2026-12-02T17:00:00Z', 'pm25': 30, 'pm10': 50, 'aqi': 50, 'co2_ppm': 600, 'temperature_c': null, 'humidity_pct': 60}
      ]
    });
    expect(h.range, HistoryRange.day);
    expect(h.points.single.pm25, 30.0);
    expect(History.fromJson({'range': '1h', 'bucket_s': 60, 'points': []}).isEmpty, isTrue);
    expect(() => History.fromJson({'range': '9y', 'bucket_s': 1, 'points': []}),
        throwsA(isA<ModelParseException>()));

    final a = AlertPrefs.fromJson({'enabled': true, 'aqi_threshold': 150.0, 'forecast_warnings': true, 'offline': false});
    expect(a.aqiThreshold, 150);
    expect(AlertPrefs.fromJson(a.toJson()), a);
    expect(() => AlertPrefs.fromJson({'enabled': true}), throwsA(isA<ModelParseException>()));

    final evs = AppEvent.listFromJson({
      'events': [
        {'id': 'e1', 'ts': '2026-12-02T17:00:00Z', 'device_id': 'PA-001', 'type': 'aqi_high', 'title': 't', 'body': 'b'}
      ]
    });
    expect(evs.single.type, EventType.aqiHigh);
    expect(Member.listFromJson({'members': [{'uid': 'u', 'role': 'owner'}]}).single.role, Role.owner);
    expect(ShareCode.fromJson({'code': 'ABCDEFGH', 'expires_at': '2026-12-02T17:10:00Z'}).code, 'ABCDEFGH');
  });

  test('controls write body', () {
    final c = Controls.fromJson(base()['controls']);
    expect(c.copyWith(mode: ControlMode.manual, fan: false, mist: true).toWriteJson(),
        {'mode': 'MANUAL', 'fan': false, 'mist': true});
    expect(c.copyWith(mode: ControlMode.eco).toWriteJson(), {'mode': 'ECO'});
    expect(ControlMode.parse('TURBO'), ControlMode.smart);
    expect(ControlMode.parse('POWER'), ControlMode.power);
    final j = base();
    (j['forecast'] as Map)['threshold'] = {'aqi': 150, 'eta_min': null};
    expect(Snapshot.fromJson(j).forecast!.threshold!.etaMin, isNull);
  });

  test('device list skips one bad record, throws if all are bad', () {
    final bad = base()..remove('device_id');
    final ok = Snapshot.listFromJson({'devices': [base(), bad]});
    expect(ok.length, 1);
    expect(ok.single.deviceId, 'PA-001');
    expect(() => Snapshot.listFromJson({'devices': [bad]}), throwsA(anything));
    expect(Snapshot.listFromJson({'devices': []}), isEmpty);
  });

  test('history drops points with null pm25', () {
    final h = History.fromJson({
      'range': '1h',
      'bucket_s': 60,
      'points': [
        {'ts': '2026-12-02T17:00:00Z', 'pm25': null},
        {'ts': '2026-12-02T17:01:00Z', 'pm25': 12.5},
      ],
    });
    expect(h.points.length, 1);
    expect(h.points.single.pm25, 12.5);
  });

  test('reported relays: real state wins while online, mismatch is flagged', () {
    final plain = Snapshot.fromJson(base());
    expect(plain.reported, isNull);
    expect(plain.fanNow, isTrue); // falls back to what was asked
    expect(plain.awaitingDevice, isFalse);

    final j = base()
      ..['reported'] = {'fan': false, 'mist': false, 'mode': 'SMART', 'at': '2026-12-02T17:00:02Z'};
    final s = Snapshot.fromJson(j);
    expect(s.reported!.mode, 'SMART');
    expect(s.reported!.at.isUtc, isTrue);
    expect(s.fanNow, isFalse);
    expect(s.awaitingDevice, isTrue);
    expect(Snapshot.fromJson(jsonDecode(jsonEncode(s.toJson()))), s);

    final off = Snapshot.fromJson(j..['online'] = false);
    expect(off.liveReport, isNull, reason: 'an offline report is not trusted');
    expect(off.fanNow, isTrue);
    expect(off.awaitingDevice, isFalse);

    final agree = Snapshot.fromJson(base()
      ..['reported'] = {'fan': true, 'mist': false, 'mode': null, 'at': '2026-12-02T17:00:02Z'});
    expect(agree.awaitingDevice, isFalse);

    // The mode is shared both ways, so the tile shows the chosen mode at once;
    // an older report with another mode only means the unit has not caught up.
    final power = Snapshot.fromJson(base()
      ..['reported'] = {'fan': true, 'mist': true, 'mode': 'POWER', 'at': '2026-12-02T17:00:02Z'});
    expect(power.modeNow, power.controls.mode);
    expect(power.awaitingDevice, isTrue);
    final manual = Snapshot.fromJson(base()
      ..['controls'] = {'mode': 'MANUAL', 'fan': false, 'mist': false, 'updated_at': '2026-12-02T17:00:00Z', 'updated_by': 'user'}
      ..['reported'] = {'fan': false, 'mist': false, 'mode': 'SMART', 'at': '2026-12-02T17:00:02Z'});
    expect(manual.modeNow, ControlMode.manual, reason: 'Manual runs as Smart on the unit');
    expect(manual.awaitingDevice, isFalse);
  });
}
