import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/air_repository.dart';
import 'package:pura_air/data/demo_repository.dart';
import 'package:pura_air/data/models.dart';

final fixedNow = DateTime.utc(2026, 12, 2, 12, 0); // 17:30 in Mumbai

DemoRepository demo({int seed = 7}) =>
    DemoRepository(seed: seed, now: () => fixedNow, latency: Duration.zero, tickInterval: const Duration(milliseconds: 10));

void main() {
  test('four Mumbai rooms labelled simulator/demo', () {
    final r = demo();
    final list = r.current;
    expect(list.map((s) => s.deviceId), ['PA-001', 'PA-002', 'PA-003', 'PA-004']);
    expect(list.map((s) => s.name), ['Bedroom', 'Kitchen', 'Living room', 'Workshop']);
    for (final s in list) {
      expect(s.source, DataSource.simulator);
      expect(s.forecast!.modelVersion, 'demo');
      expect(s.cause!.modelVersion, 'demo');
      expect(s.reading!.pm25, greaterThan(0));
      expect(s.forecast!.points.map((p) => p.horizonMin), [10, 30, 60]);
      final p = s.forecast!.points.first;
      expect(p.pm25Low, lessThanOrEqualTo(p.pm25));
      expect(p.pm25High, greaterThanOrEqualTo(p.pm25));
      final probs = s.cause!.probabilities.values.reduce((a, b) => a + b);
      expect(probs, closeTo(1.0, 0.03));
      // The JSON must satisfy our own strict parser.
      expect(Snapshot.fromJson(jsonDecode(jsonEncode(s.toJson()))), s);
    }
    r.dispose();
  });

  test('deterministic for the same seed and clock, different for another seed', () {
    final a = demo(), b = demo(), c = demo(seed: 99);
    a.advance(const Duration(minutes: 30));
    b.advance(const Duration(minutes: 30));
    c.advance(const Duration(minutes: 30));
    expect(jsonEncode(a.current.map((s) => s.toJson()).toList()),
        jsonEncode(b.current.map((s) => s.toJson()).toList()));
    expect(c.current.first.reading!.pm25, isNot(a.current.first.reading!.pm25));
  });

  test('history for every range is bounded and ordered', () async {
    final r = demo();
    final h1 = await r.history('PA-001', HistoryRange.hour);
    final h24 = await r.history('PA-001', HistoryRange.day);
    final h7 = await r.history('PA-001', HistoryRange.week);
    expect(h1.points.length, 12);
    expect(h24.points.length, 288);
    expect(h7.points.length, inInclusiveRange(300, 400));
    expect(h7.bucketSeconds, 1800);
    for (final h in [h1, h24, h7]) {
      for (var i = 1; i < h.points.length; i++) {
        expect(h.points[i].ts.isAfter(h.points[i - 1].ts), isTrue);
      }
    }
    await expectLater(r.history('nope', HistoryRange.hour), throwsA(isA<ApiException>()));
    // The week spans ~7 days.
    expect(h7.points.last.ts.difference(h7.points.first.ts).inDays, greaterThanOrEqualTo(6));
  });

  test('outdoor-driven PM stays in a plausible range across a week', () async {
    final r = demo();
    final h = await r.history('PA-002', HistoryRange.week);
    for (final p in h.points) {
      expect(p.pm25, inInclusiveRange(0, 800));
      expect(p.aqi, inInclusiveRange(0, 500));
    }
  });

  test('fan on/off changes the physics: fan lowers PM2.5', () async {
    Future<double> run(bool fan) async {
      final r = demo();
      await r.setControls('PA-002', mode: ControlMode.manual, fan: fan, mist: false);
      r.triggerEvent('cooking', deviceId: 'PA-002');
      r.advance(const Duration(minutes: 20));
      return r.current[1].reading!.pm25;
    }

    final off = await run(false);
    final on = await run(true);
    expect(on, lessThan(off * 0.8));
  });

  test('mist raises humidity slowly', () async {
    Future<double> run(bool mist) async {
      final r = demo();
      await r.setControls('PA-001', mode: ControlMode.manual, fan: false, mist: mist);
      r.advance(const Duration(hours: 2));
      return r.current[0].reading!.humidityPct!;
    }

    final dry = await run(false), wet = await run(true);
    expect(wet - dry, inInclusiveRange(4, 14));
  });

  test('ECO and POWER set outputs; SMART turns fan on during an event', () async {
    final r = demo();
    var c = await r.setControls('PA-001', mode: ControlMode.eco);
    expect([c.fan, c.mist], [true, false]);
    c = await r.setControls('PA-001', mode: ControlMode.power);
    expect([c.fan, c.mist], [true, true]);
    await r.setControls('PA-003', mode: ControlMode.smart);
    r.triggerEvent('smoke', deviceId: 'PA-003');
    r.advance(const Duration(minutes: 8));
    final s = r.current[2];
    expect(s.controls.mode, ControlMode.smart);
    expect(s.controls.fan, isTrue);
    expect(s.controls.updatedBy, 'auto');
  });

  test('forecast threshold follows alert prefs', () async {
    final r = demo();
    expect(r.current[0].forecast!.threshold!.aqi, 150);
    await r.putAlerts(AlertPrefs.defaults.copyWith(aqiThreshold: 20));
    r.advance(const Duration(seconds: 20));
    final t = r.current[0].forecast!.threshold!;
    expect(t.aqi, 20);
    expect(t.etaMin, isNotNull);
  });

  test('cooking event raises PM2.5 and is identified, confidence grows', () async {
    final r = demo();
    await r.setControls('PA-002', mode: ControlMode.manual, fan: false, mist: false);
    final before = r.current[1];
    r.triggerEvent('cooking', deviceId: 'PA-002');
    r.advance(const Duration(minutes: 1));
    final early = r.current[1];
    r.advance(const Duration(minutes: 10));
    final later = r.current[1];
    expect(later.reading!.pm25, greaterThan(before.reading!.pm25 + 30));
    expect(later.cause!.label, CauseLabel.cooking);
    expect(later.cause!.confidence, greaterThan(early.cause!.confidence));
    expect(later.cause!.uncertain, isFalse);
    expect(early.cause!.uncertain, isTrue);
    expect(later.aqi!.value, greaterThan(before.aqi!.value));
  });

  test('forecast has a positive, non-negative uncertainty band', () {
    final r = demo();
    r.triggerEvent('dust', deviceId: 'PA-001');
    r.advance(const Duration(minutes: 3));
    final f = r.current[0].forecast!;
    for (final p in f.points) {
      expect(p.pm25High - p.pm25Low, greaterThan(0));
      expect(p.pm25Low, greaterThanOrEqualTo(0));
    }
    expect(() => r.triggerEvent('flood'), throwsArgumentError);
  });

  test('validation, ownership, sharing, claim, remove', () async {
    final r = demo();
    await expectLater(r.rename('PA-001', name: ''), throwsA(isA<ApiException>()));
    expect((await r.rename('PA-001', name: 'Master', room: 'bedroom')).name, 'Master');
    final share = await r.share('PA-001');
    expect(share.code.length, 8);
    expect((await r.join(share.code)).deviceId, 'PA-001');
    await expectLater(r.join(share.code), throwsA(isA<ApiException>())); // single use
    expect((await r.members('PA-001')).length, 2);
    await r.removeMember('PA-001', 'demo-guest');
    expect((await r.members('PA-001')).length, 1);
    await expectLater(r.removeMember('PA-001', 'demo-user'), throwsA(isA<ApiException>()));
    await expectLater(r.claim(deviceId: 'PA-001', claimCode: 'abcd', name: 'x', room: 'other'),
        throwsA(isA<ApiException>().having((e) => e.code, 'code', 'CONFLICT')));
    final s = await r.claim(deviceId: 'PA-777', claimCode: 'abcd', name: 'Study', room: 'office');
    expect(s.reading, isNotNull);
    expect(r.current.length, 5);
    await r.remove('PA-777');
    expect(r.current.length, 4);
  });

  test('the workshop always has bad air, the fan on, and a smoke cause', () {
    final s = demo().current.last;
    expect(s.aqi!.value, greaterThan(200));
    expect(s.controls.fan, isTrue);
    expect(s.cause!.label, CauseLabel.smoke);
    expect(s.reading!.pm10, greaterThan(s.reading!.pm25));
  });

  test('alerts and events', () async {
    final r = demo();
    expect((await r.getAlerts()), AlertPrefs.defaults);
    final next = AlertPrefs.defaults.copyWith(aqiThreshold: 120);
    expect(await r.putAlerts(next), next);
    await r.setControls('PA-001', mode: ControlMode.manual, fan: true, mist: true);
    final ev = await r.events();
    expect(ev.first.type, EventType.control);
    expect(ev.length, lessThanOrEqualTo(50));
    for (var i = 1; i < ev.length; i++) {
      expect(ev[i].ts.isAfter(ev[i - 1].ts), isFalse);
    }
  });

  test('simulated errors fail calls and report offline on tick', () async {
    final r = DemoRepository(
        now: () => fixedNow, latency: Duration.zero, simulateErrors: true, tickInterval: const Duration(milliseconds: 10));
    await expectLater(r.getAlerts(), throwsA(isA<ApiException>().having((e) => e.code, 'code', 'UPSTREAM_UNAVAILABLE')));
    final sub = r.watchDevices().listen((_) {});
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(r.connection, ConnectionStatus.offline);
    expect(r.lastError, isA<ApiException>());
    r.simulateErrors = false;
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(r.connection, ConnectionStatus.live);
    await sub.cancel();
    r.dispose();
  });

  test('live ticks advance simulated time by 20 s and stop when unwatched', () async {
    final r = demo();
    final t0 = r.simTime;
    final sub = r.watchDevices().listen((_) {});
    int ticks() => r.simTime.difference(t0).inSeconds ~/ 20;
    // Wait for ticks, not a fixed time, so a slow machine cannot flake.
    final deadline = DateTime.now().add(const Duration(seconds: 5));
    while (ticks() <= 2 && DateTime.now().isBefore(deadline)) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    await sub.cancel();
    expect(ticks(), greaterThan(2));
    expect(r.simTime.difference(t0).inSeconds % 20, 0, reason: 'whole 20 s steps');
    final t1 = r.simTime;
    await Future<void>.delayed(const Duration(milliseconds: 50));
    expect(r.simTime, t1);
    r.dispose();
  });
}
