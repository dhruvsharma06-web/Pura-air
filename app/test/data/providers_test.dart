import 'dart:async';

import 'package:flutter/material.dart' show ThemeMode;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/air_repository.dart';
import 'package:pura_air/data/demo_repository.dart';
import 'package:pura_air/data/models.dart';
import 'package:pura_air/state/providers.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Demo repository whose control writes can be held, delayed or failed.
class TestRepo extends DemoRepository {
  TestRepo()
      : super(now: () => DateTime.utc(2026, 12, 2, 12), latency: Duration.zero, tickInterval: const Duration(hours: 1));

  bool failWrites = false;
  Completer<void>? gate;
  final List<bool> sent = [];

  @override
  Future<Controls> setControls(String id,
      {required ControlMode mode, bool? fan, bool? mist}) async {
    sent.add(fan ?? false);
    if (gate != null) await gate!.future;
    if (failWrites) throw const ApiException('UPSTREAM_UNAVAILABLE', 'down');
    return super.setControls(id, mode: mode, fan: fan, mist: mist);
  }
}

/// Demo repository whose alert writes can be held open, in order.
class AlertsRepo extends DemoRepository {
  AlertsRepo()
      : super(now: () => DateTime.utc(2026, 12, 2, 12), latency: Duration.zero, tickInterval: const Duration(hours: 1));

  final List<Completer<void>> gates = [];
  final List<int> sent = [];

  @override
  Future<AlertPrefs> putAlerts(AlertPrefs prefs) async {
    sent.add(prefs.aqiThreshold);
    if (gates.isNotEmpty) await gates.removeAt(0).future;
    return super.putAlerts(prefs);
  }
}

Future<ProviderContainer> boot(TestRepo repo) async {
  SharedPreferences.setMockInitialValues({});
  final c = ProviderContainer(overrides: [airRepositoryProvider.overrideWithValue(repo)]);
  addTearDown(c.dispose);
  c.listen(devicesProvider, (_, _) {});
  c.listen(controlActionsProvider, (_, _) {});
  await c.read(rawDevicesProvider.future);
  return c;
}

Controls shown(ProviderContainer c, String id) =>
    c.read(devicesProvider).value!.firstWhere((s) => s.deviceId == id).controls;

void main() {
  test('devices and selected snapshot default to first, selection persists', () async {
    final repo = TestRepo();
    final c = await boot(repo);
    expect(c.read(selectedSnapshotProvider)!.deviceId, 'PA-001');
    await c.read(selectedDeviceIdProvider.notifier).select('PA-003');
    expect(c.read(selectedSnapshotProvider)!.deviceId, 'PA-003');
    expect((await SharedPreferences.getInstance()).getString('selected_device_id'), 'PA-003');

    // New container restores it.
    final c2 = ProviderContainer(overrides: [airRepositoryProvider.overrideWithValue(repo)]);
    addTearDown(c2.dispose);
    c2.listen(selectedDeviceIdProvider, (_, _) {});
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(c2.read(selectedDeviceIdProvider), 'PA-003');
    final h = await c.read(historyForProvider(('PA-003', HistoryRange.hour)).future);
    expect(h.points.length, 12);
  });

  test('theme mode defaults to system, persists', () async {
    SharedPreferences.setMockInitialValues({});
    final c = ProviderContainer();
    addTearDown(c.dispose);
    c.listen(themeModeProvider, (_, _) {});
    expect(c.read(themeModeProvider), ThemeMode.system);
    await c.read(themeModeProvider.notifier).set(ThemeMode.dark);
    expect(c.read(themeModeProvider), ThemeMode.dark);
    expect((await SharedPreferences.getInstance()).getString('theme_mode'), 'dark');

    final c2 = ProviderContainer();
    addTearDown(c2.dispose);
    c2.listen(themeModeProvider, (_, _) {});
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(c2.read(themeModeProvider), ThemeMode.dark);
  });

  test('optimistic update is visible before the server answers, then confirmed', () async {
    final repo = TestRepo()..gate = Completer<void>();
    final c = await boot(repo);
    final f = c.read(controlActionsProvider.notifier).setControls('PA-001', mode: ControlMode.manual, fan: true);
    await Future<void>.delayed(Duration.zero);
    expect(shown(c, 'PA-001').fan, isTrue);
    expect(shown(c, 'PA-001').mode, ControlMode.manual);
    repo.gate!.complete();
    expect(await f, isTrue);
    expect(shown(c, 'PA-001').fan, isTrue);
    expect(c.read(actionErrorProvider), isNull);
  });

  test('failed write rolls back and reports the error', () async {
    final repo = TestRepo()..failWrites = true;
    final c = await boot(repo);
    final before = shown(c, 'PA-002');
    final ok = await c.read(controlActionsProvider.notifier).setControls('PA-002', mode: ControlMode.manual, fan: true, mist: true);
    expect(ok, isFalse);
    expect(shown(c, 'PA-002'), before);
    expect(c.read(controlActionsProvider), isEmpty);
    expect(c.read(actionErrorProvider)!.code, 'UPSTREAM_UNAVAILABLE');
    c.read(actionErrorProvider.notifier).clear();
    expect(c.read(actionErrorProvider), isNull);
  });

  test('fan or mist without mode switches to MANUAL keeping the other output', () async {
    final repo = TestRepo();
    final c = await boot(repo);
    final n = c.read(controlActionsProvider.notifier);
    await n.setControls('PA-001', mode: ControlMode.power);
    expect([shown(c, 'PA-001').fan, shown(c, 'PA-001').mist], [true, true]);
    await n.setControls('PA-001', fan: false);
    final s = shown(c, 'PA-001');
    expect([s.mode, s.fan, s.mist], [ControlMode.manual, false, true]);
  });

  test('ECO and POWER show their outputs optimistically', () async {
    final repo = TestRepo()..gate = Completer<void>();
    final c = await boot(repo);
    final n = c.read(controlActionsProvider.notifier);
    final f = n.setControls('PA-002', mode: ControlMode.eco);
    await Future<void>.delayed(Duration.zero);
    expect([shown(c, 'PA-002').fan, shown(c, 'PA-002').mist], [true, false]);
    repo.gate!.complete();
    await f;
    await n.setControls('PA-002', mode: ControlMode.power);
    expect([shown(c, 'PA-002').fan, shown(c, 'PA-002').mist], [true, true]);
  });

  test('alerts save is optimistic with rollback', () async {
    final repo = TestRepo();
    final c = ProviderContainer(overrides: [airRepositoryProvider.overrideWithValue(repo)]);
    addTearDown(c.dispose);
    c.listen(alertsProvider, (_, _) {});
    final initial = await c.read(alertsProvider.future);
    final n = c.read(alertsProvider.notifier);
    expect(await n.save(initial.copyWith(aqiThreshold: 100)), isTrue);
    expect(c.read(alertsProvider).value!.aqiThreshold, 100);
    repo.simulateErrors = true;
    expect(await n.save(initial.copyWith(aqiThreshold: 300)), isFalse);
    expect(c.read(alertsProvider).value!.aqiThreshold, 100);
    expect(n.lastError!.code, 'UPSTREAM_UNAVAILABLE');
    // Shown inline in the Alerts box, not as a second snackbar.
    expect(c.read(actionErrorProvider), isNull);
  });

  test('quick alert saves are sent in order and the newest wins', () async {
    final repo = AlertsRepo();
    final c = ProviderContainer(overrides: [airRepositoryProvider.overrideWithValue(repo)]);
    addTearDown(c.dispose);
    c.listen(alertsProvider, (_, _) {});
    final initial = await c.read(alertsProvider.future);
    final n = c.read(alertsProvider.notifier);
    final gate = Completer<void>();
    repo.gates.add(gate);
    final first = n.save(initial.copyWith(aqiThreshold: 120));
    final second = n.save(initial.copyWith(aqiThreshold: 180));
    await Future<void>.delayed(Duration.zero);
    expect(repo.sent, [120], reason: 'second waits for the first');
    expect(c.read(alertsProvider).value!.aqiThreshold, 180);
    gate.complete();
    expect(await first, isTrue);
    expect(await second, isTrue);
    expect(repo.sent, [120, 180]);
    expect(c.read(alertsProvider).value!.aqiThreshold, 180);
  });

  test('connection status stream starts with current state', () async {
    final repo = TestRepo();
    final c = ProviderContainer(overrides: [airRepositoryProvider.overrideWithValue(repo)]);
    addTearDown(c.dispose);
    c.listen(connectionStatusProvider, (_, _) {});
    expect(await c.read(connectionStatusProvider.future), ConnectionStatus.live);
  });
}
