/// Riverpod 3 providers wiring the data layer to the UI.
library;

import 'dart:async';

import 'package:flutter/material.dart' show ThemeMode;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../data/air_repository.dart';
import '../data/api_repository.dart';
import '../data/demo_repository.dart';
import '../data/models.dart';
import 'auth_providers.dart';

// ----------------------------------------------------------------- config

enum BackendMode { demo, api, firebase }

const String _backendEnv = String.fromEnvironment(
  'BACKEND',
  defaultValue: 'demo',
);

/// `--dart-define=BACKEND=demo` (default) uses the simulator, `firebase`
/// talks to API_URL with Firebase sign-in, anything else talks to API_URL.
final backendModeProvider = Provider<BackendMode>(
  (ref) => switch (_backendEnv) {
    'demo' => BackendMode.demo,
    'firebase' => BackendMode.firebase,
    _ => BackendMode.api,
  },
);

/// Override in tests with a fake repository.
///
/// In Firebase mode the repository is rebuilt for each signed-in account, so
/// its cache (devices, readings) and everything that watches it (alerts,
/// control overrides) can never carry one user's data over to the next.
final airRepositoryProvider = Provider<AirRepository>((ref) {
  final repo = switch (ref.watch(backendModeProvider)) {
    BackendMode.demo => DemoRepository(),
    BackendMode.api => ApiRepository(),
    BackendMode.firebase => () {
      ref.watch(authUidProvider);
      return ApiRepository(
        tokenProvider: ref.watch(firebaseTokenProviderProvider),
        requireToken: true,
      );
    }(),
  };
  ref.onDispose(repo.dispose);
  return repo;
});

final sharedPreferencesProvider = FutureProvider<SharedPreferences>(
  (ref) => SharedPreferences.getInstance(),
);

Duration? _noRetry(int count, Object error) =>
    null; // repositories retry themselves

// ---------------------------------------------------------------- devices

final rawDevicesProvider = StreamProvider<List<Snapshot>>(
  (ref) => ref.watch(airRepositoryProvider).watchDevices(),
  retry: _noRetry,
);

/// Devices with optimistic control overrides applied.
final devicesProvider = Provider<AsyncValue<List<Snapshot>>>((ref) {
  final raw = ref.watch(rawDevicesProvider);
  final overrides = ref.watch(controlActionsProvider);
  if (overrides.isEmpty) return raw;
  return raw.whenData(
    (list) => [
      for (final s in list)
        overrides[s.deviceId] == null
            ? s
            : s.copyWith(controls: overrides[s.deviceId]!.controls),
    ],
  );
});

class SelectedDeviceId extends Notifier<String?> {
  static const _key = 'selected_device_id';

  bool _hadUser = false;

  @override
  String? build() {
    // Rebuilt on every account change, so the old account's choice never
    // carries over.
    final uid = ref.watch(authUidProvider);
    if (uid != null) {
      _hadUser = true;
      _load();
    } else if (_hadUser) {
      // A real sign-out (not a cold start): forget the saved choice too.
      _hadUser = false;
      _forget();
    }
    return null;
  }

  Future<void> _forget() async {
    try {
      final prefs = await ref.read(sharedPreferencesProvider.future);
      await prefs.remove(_key);
    } catch (_) {
      // Best effort.
    }
  }

  Future<void> _load() async {
    try {
      final prefs = await ref.read(sharedPreferencesProvider.future);
      final saved = prefs.getString(_key);
      if (ref.mounted && state == null && saved != null) state = saved;
    } catch (_) {
      // Persistence is best effort; selection still works in memory.
    }
  }

  Future<void> select(String id) async {
    state = id;
    try {
      final prefs = await ref.read(sharedPreferencesProvider.future);
      await prefs.setString(_key, id);
    } catch (_) {
      // Best effort, see above.
    }
  }
}

final selectedDeviceIdProvider = NotifierProvider<SelectedDeviceId, String?>(
  SelectedDeviceId.new,
);

/// The chosen device, else the first one, else null (none yet / loading).
final selectedSnapshotProvider = Provider<Snapshot?>((ref) {
  final list = ref.watch(devicesProvider).value;
  if (list == null || list.isEmpty) return null;
  final id = ref.watch(selectedDeviceIdProvider);
  for (final s in list) {
    if (s.deviceId == id) return s;
  }
  return list.first;
});

// ------------------------------------------------------- history, events

/// History for a specific device and range; refreshes every 30 s while watched.
final historyForProvider = FutureProvider.autoDispose
    .family<History, (String, HistoryRange)>((ref, key) {
      final timer = Timer(const Duration(seconds: 30), ref.invalidateSelf);
      ref.onDispose(timer.cancel);
      return ref.watch(airRepositoryProvider).history(key.$1, key.$2);
    }, retry: _noRetry);

final eventsProvider = FutureProvider.autoDispose<List<AppEvent>>(
  (ref) => ref.watch(airRepositoryProvider).events(),
  retry: _noRetry,
);

// ------------------------------------------------------------------ alerts

/// Last failed write (controls, alerts). UI shows it once, then calls clear().
class ActionError extends Notifier<ApiException?> {
  @override
  ApiException? build() => null;
  void report(Object e) => state = e is ApiException
      ? e
      : ApiException('INTERNAL', e.toString(), cause: e);
  void clear() => state = null;
}

final actionErrorProvider = NotifierProvider<ActionError, ApiException?>(
  ActionError.new,
);

class AlertsNotifier extends AsyncNotifier<AlertPrefs> {
  int _seq = 0;
  AlertPrefs? _confirmed;
  Future<void> _queue = Future.value();

  /// Why the latest save failed, for the Alerts box to show inline.
  ApiException? lastError;

  @override
  Future<AlertPrefs> build() async {
    final prefs = await ref.watch(airRepositoryProvider).getAlerts();
    _confirmed = prefs;
    return prefs;
  }

  /// Optimistic save. Saves are sent one at a time, in order, so a quick
  /// switch then slider change can never land out of order. Only the newest
  /// save decides what is shown; on failure it rolls back to the last value
  /// the server confirmed, sets [lastError] and returns false.
  Future<bool> save(AlertPrefs next) {
    final seq = ++_seq;
    final repo = ref.read(airRepositoryProvider);
    state = AsyncData(next);
    lastError = null;
    final done = Completer<bool>();
    _queue = _queue.then((_) async {
      // The account changed (provider rebuilt) while this save was queued.
      if (!ref.mounted) return done.complete(false);
      try {
        final saved = await repo.putAlerts(next);
        _confirmed = saved;
        if (ref.mounted && seq == _seq) state = AsyncData(saved);
        done.complete(true);
      } catch (e) {
        final superseded = seq != _seq;
        if (ref.mounted && !superseded) {
          lastError = e is ApiException
              ? e
              : ApiException('INTERNAL', e.toString(), cause: e);
          final back = _confirmed;
          if (back != null) state = AsyncData(back);
        }
        // A newer save is on its way and will decide the final value.
        done.complete(superseded);
      }
    });
    return done.future;
  }
}

final alertsProvider = AsyncNotifierProvider<AlertsNotifier, AlertPrefs>(
  AlertsNotifier.new,
  retry: _noRetry,
);

// ----------------------------------------------------------------- theme

class ThemeModeNotifier extends Notifier<ThemeMode> {
  static const _key = 'theme_mode';

  @override
  ThemeMode build() {
    _load();
    return ThemeMode.system;
  }

  Future<void> _load() async {
    try {
      final prefs = await ref.read(sharedPreferencesProvider.future);
      final saved = prefs.getString(_key);
      final mode = ThemeMode.values.where((m) => m.name == saved).firstOrNull;
      if (ref.mounted && mode != null) state = mode;
    } catch (_) {
      // Best effort; default stays system.
    }
  }

  Future<void> set(ThemeMode mode) async {
    state = mode;
    try {
      final prefs = await ref.read(sharedPreferencesProvider.future);
      await prefs.setString(_key, mode.name);
    } catch (_) {
      // Best effort.
    }
  }
}

final themeModeProvider = NotifierProvider<ThemeModeNotifier, ThemeMode>(
  ThemeModeNotifier.new,
);

// -------------------------------------------------------------- connection

final connectionStatusProvider = StreamProvider<ConnectionStatus>((ref) async* {
  final repo = ref.watch(airRepositoryProvider);
  yield repo.connection;
  yield* repo.connectionChanges;
}, retry: _noRetry);

// ---------------------------------------------------------------- controls

class ControlOverride {
  const ControlOverride(this.controls, this.seq, {required this.pending});
  final Controls controls;
  final int seq;

  /// True until the server has answered for this write.
  final bool pending;
}

/// Optimistic control writes. State maps device id to the value the UI should
/// show until the server confirms (then it is dropped on the next data event)
/// or rejects (rolled back).
class ControlActions extends Notifier<Map<String, ControlOverride>> {
  int _seq = 0;
  final Map<String, Future<void>> _chain = {};

  @override
  Map<String, ControlOverride> build() {
    // A new repository (account change) starts with no pending writes.
    ref.watch(airRepositoryProvider);
    _chain.clear();
    // Drop confirmed overrides once fresh server data has arrived.
    ref.listen(rawDevicesProvider, (_, next) {
      if (!next.hasValue || state.isEmpty) return;
      final keep = {
        for (final e in state.entries)
          if (e.value.pending) e.key: e.value,
      };
      if (keep.length != state.length) state = keep;
    });
    return {};
  }

  Controls? _effective(String id) {
    final o = state[id];
    if (o != null) return o.controls;
    for (final s in ref.read(rawDevicesProvider).value ?? const <Snapshot>[]) {
      if (s.deviceId == id) return s.controls;
    }
    return null;
  }

  int _apply(String id, Controls next) {
    final seq = ++_seq;
    state = {...state, id: ControlOverride(next, seq, pending: true)};
    return seq;
  }

  /// Immediate optimistic write. Returns true on success; on failure rolls
  /// back, reports via [actionErrorProvider] and returns false.
  /// Passing [fan] or [mist] without [mode] switches to MANUAL and keeps the
  /// other output. ECO shows fan on / mist off, POWER fan on / mist on.
  Future<bool> setControls(
    String id, {
    ControlMode? mode,
    bool? fan,
    bool? mist,
  }) {
    final base = _effective(id);
    if (base == null) {
      ref
          .read(actionErrorProvider.notifier)
          .report(const ApiException('NOT_FOUND', 'Device not found'));
      return Future.value(false);
    }
    final m =
        mode ??
        ((fan != null || mist != null) ? ControlMode.manual : base.mode);
    final next = switch (m) {
      ControlMode.eco => base.copyWith(mode: m, fan: true, mist: false),
      ControlMode.power => base.copyWith(mode: m, fan: true, mist: true),
      ControlMode.manual => base.copyWith(
        mode: m,
        fan: fan ?? base.fan,
        mist: mist ?? base.mist,
      ),
      ControlMode.smart => base.copyWith(mode: m),
    };
    final seq = _apply(id, next);
    return _send(id, seq);
  }

  /// Sends the override for [id] (if it is still the newest), serialised per
  /// device so the server sees writes in order.
  Future<bool> _send(String id, int seq) {
    final done = Completer<bool>();
    _chain[id] = (_chain[id] ?? Future<void>.value()).then((_) async {
      if (!ref.mounted) return done.complete(false);
      final cur = state[id];
      if (cur == null || cur.seq != seq) {
        return done.complete(true); // superseded
      }
      final c = cur.controls;
      try {
        final result = await ref
            .read(airRepositoryProvider)
            .setControls(id, mode: c.mode, fan: c.fan, mist: c.mist);
        if (ref.mounted && state[id]?.seq == seq) {
          state = {...state, id: ControlOverride(result, seq, pending: false)};
        }
        done.complete(true);
      } catch (e) {
        if (ref.mounted) {
          if (state[id]?.seq == seq) state = {...state}..remove(id); // rollback
          ref.read(actionErrorProvider.notifier).report(e);
        }
        done.complete(false);
      }
    });
    return done.future;
  }
}

final controlActionsProvider =
    NotifierProvider<ControlActions, Map<String, ControlOverride>>(
      ControlActions.new,
    );
