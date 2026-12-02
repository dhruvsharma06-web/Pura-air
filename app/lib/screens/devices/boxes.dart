import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/auth_service.dart';
import '../../data/demo_repository.dart';
import '../../data/models.dart';
import '../../design/glass.dart';
import '../../design/icons.dart';
import '../../design/tokens.dart';
import '../../state/auth_providers.dart';
import '../../state/providers.dart';
import '../../widgets/common.dart';
import 'device_sheets.dart';

/// Shared header for the plain boxes.
class _BoxTitle extends StatelessWidget {
  const _BoxTitle(this.title, [this.body]);
  final String title;
  final String? body;

  @override
  Widget build(BuildContext context) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: context.type.titleLarge),
          if (body != null) ...[
            const SizedBox(height: Gap.xs),
            Text(body!, style: context.type.bodyMedium),
          ],
          const SizedBox(height: Gap.m),
        ],
      );
}

class AddDeviceBox extends StatelessWidget {
  const AddDeviceBox({super.key});

  @override
  Widget build(BuildContext context) => Glass(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const _BoxTitle('Add a device',
                'Set up a new purifier, or join one someone shared with you.'),
            AirButton('Add', onTap: () => showAddDeviceSheet(context)),
          ],
        ),
      );
}

// ------------------------------------------------------------------ alerts

class AlertsBox extends ConsumerStatefulWidget {
  const AlertsBox({super.key});
  @override
  ConsumerState<AlertsBox> createState() => _AlertsBoxState();
}

class _AlertsBoxState extends ConsumerState<AlertsBox> {
  double? _drag;
  String? _error;

  Future<void> _save(AlertPrefs next) async {
    setState(() => _error = null);
    final ok = await ref.read(alertsProvider.notifier).save(next);
    if (!ok && mounted) {
      final e = ref.read(actionErrorProvider);
      ref.read(actionErrorProvider.notifier).clear();
      setState(() => _error =
          'Could not save. ${e == null ? 'Please try again.' : e.friendlyMessage}');
    }
  }

  @override
  Widget build(BuildContext context) {
    final alerts = ref.watch(alertsProvider);
    return Glass(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const _BoxTitle('Alerts'),
          alerts.when(
            loading: () => Text('Loading your alert settings.',
                style: context.type.bodyMedium),
            error: (e, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ErrorLine(
                    'Could not load alert settings. ${friendly(e)}'),
                const SizedBox(height: Gap.m),
                AirButton('Try again',
                    quiet: true,
                    onTap: () => ref.invalidate(alertsProvider)),
              ],
            ),
            data: (p) {
              final level = (_drag ?? p.aqiThreshold.toDouble())
                  .clamp(50, 400)
                  .toDouble();
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _SwitchRow('Air quality alerts',
                      'Tell me when the air gets bad.', p.enabled,
                      (v) => _save(_copy(p, enabled: v))),
                  _SwitchRow('Forecast warnings',
                      'Tell me before it gets bad.', p.forecastWarnings,
                      p.enabled ? (v) => _save(_copy(p, forecast: v)) : null),
                  _SwitchRow('Device offline',
                      'Tell me when a purifier stops reporting.', p.offline,
                      (v) => _save(_copy(p, offline: v))),
                  const SizedBox(height: Gap.s),
                  Text('Alert above AQI ${level.round()}',
                      style: context.type.titleMedium),
                  Semantics(
                    label: 'Alert threshold, AQI',
                    value: '${level.round()}',
                    child: SliderTheme(
                      data: SliderTheme.of(context).copyWith(
                        activeTrackColor: context.air.accent,
                        inactiveTrackColor: context.air.hairline,
                        thumbColor: context.air.accent,
                        overlayColor:
                            context.air.accent.withValues(alpha: .12),
                        trackHeight: 4,
                      ),
                      child: Slider(
                        value: level,
                        min: 50,
                        max: 400,
                        divisions: 14,
                        label: '${level.round()}',
                        onChanged: p.enabled
                            ? (v) => setState(() => _drag = v)
                            : null,
                        onChangeEnd: p.enabled
                            ? (v) {
                                setState(() => _drag = null);
                                _save(_copy(p, threshold: v.round()));
                              }
                            : null,
                      ),
                    ),
                  ),
                  ErrorLine(_error),
                ],
              );
            },
          ),
        ],
      ),
    );
  }

  AlertPrefs _copy(AlertPrefs p,
          {bool? enabled, bool? forecast, bool? offline, int? threshold}) =>
      AlertPrefs(
        enabled: enabled ?? p.enabled,
        aqiThreshold: threshold ?? p.aqiThreshold,
        forecastWarnings: forecast ?? p.forecastWarnings,
        offline: offline ?? p.offline,
      );
}

class _SwitchRow extends StatelessWidget {
  const _SwitchRow(this.title, this.body, this.value, this.onChanged);
  final String title, body;
  final bool value;
  final ValueChanged<bool>? onChanged;

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    return MergeSemantics(
      child: Semantics(
        label: '$title. $body',
        child: Row(
          children: [
            Expanded(
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: Gap.s),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title, style: context.type.titleMedium),
                    Text(body, style: context.type.bodySmall),
                  ],
                ),
              ),
            ),
            const SizedBox(width: Gap.m),
            Switch(
              value: value,
              onChanged: onChanged,
              activeThumbColor: t.onAccent,
              activeTrackColor: t.accent,
              inactiveThumbColor: Colors.white,
              inactiveTrackColor: t.inkFaint,
              trackOutlineColor: const WidgetStatePropertyAll(Colors.transparent),
              materialTapTargetSize: MaterialTapTargetSize.padded,
            ),
          ],
        ),
      ),
    );
  }
}

// ------------------------------------------------------------------ events

class EventsBox extends ConsumerStatefulWidget {
  const EventsBox({super.key});

  static IconData iconFor(EventType t) => switch (t) {
        EventType.aqiHigh => PhosphorIconsRegular.warning,
        EventType.forecastHigh => PhosphorIconsRegular.trendUp,
        EventType.offline => PhosphorIconsRegular.wifiSlash,
        EventType.control => PhosphorIconsRegular.sliders,
        EventType.unknown => PhosphorIconsRegular.bell,
      };

  /// One short line: the body without the repeated alert-level sentence.
  static String lineFor(AppEvent e) {
    final body = e.body
        .replaceAll(RegExp(r',?\s*above your alert level( of \d+)?'), '')
        .trim();
    return [if (body.isNotEmpty) body, agoText(e.ts)].join(' \u00b7 ');
  }

  @override
  ConsumerState<EventsBox> createState() => _EventsBoxState();
}

class _EventsBoxState extends ConsumerState<EventsBox> {
  bool _all = false;

  @override
  Widget build(BuildContext context) {
    final events = ref.watch(eventsProvider);
    final t = context.air;
    return Glass(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const _BoxTitle('Recent events'),
          events.when(
            loading: () =>
                Text('Loading events.', style: context.type.bodyMedium),
            error: (e, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ErrorLine('Could not load events. ${friendly(e)}'),
                const SizedBox(height: Gap.m),
                AirButton('Try again',
                    quiet: true, onTap: () => ref.invalidate(eventsProvider)),
              ],
            ),
            data: (list) {
              if (list.isEmpty) {
                return Text(
                    'Nothing yet. Alerts and changes will show up here.',
                    style: context.type.bodyMedium);
              }
              final shown = list.take(_all ? 8 : 4).toList();
              final more = list.length > 4 && list.take(8).length > 4;
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final e in shown)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: Gap.s),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Icon(EventsBox.iconFor(e.type),
                              size: 22, color: t.inkSoft),
                          const SizedBox(width: Gap.m),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(e.title, style: context.type.titleMedium),
                                Text(EventsBox.lineFor(e),
                                    style: context.type.bodySmall),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  if (more) ...[
                    const SizedBox(height: Gap.s),
                    AirButton(_all ? 'Show fewer' : 'Show all',
                        quiet: true, onTap: () => setState(() => _all = !_all)),
                  ],
                ],
              );
            },
          ),
        ],
      ),
    );
  }
}

// -------------------------------------------------------------- appearance

class AppearanceBox extends ConsumerWidget {
  const AppearanceBox({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) => Glass(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const _BoxTitle('Appearance'),
            Choice<ThemeMode>(
              value: ref.watch(themeModeProvider),
              options: const {
                ThemeMode.system: 'System',
                ThemeMode.light: 'Light',
                ThemeMode.dark: 'Dark',
              },
              onChanged: (m) => ref.read(themeModeProvider.notifier).set(m),
            ),
          ],
        ),
      );
}

// -------------------------------------------------------------------- demo

class DemoBox extends ConsumerStatefulWidget {
  const DemoBox({super.key});
  @override
  ConsumerState<DemoBox> createState() => _DemoBoxState();
}

class _DemoBoxState extends ConsumerState<DemoBox> {
  String? _done;

  void _fire(String kind, String label) {
    final repo = ref.read(airRepositoryProvider);
    final s = ref.read(selectedSnapshotProvider);
    if (repo is! DemoRepository || s == null) return;
    repo.triggerEvent(kind, deviceId: s.deviceId);
    // The simulator ramps slowly; skip ahead so the change shows at once.
    repo.advance(const Duration(minutes: 6));
    setState(() => _done =
        '${label[0].toUpperCase()}${label.substring(1)} started in ${s.name}. Watch Home for a few minutes.');
  }

  @override
  Widget build(BuildContext context) {
    if (ref.watch(backendModeProvider) != BackendMode.demo) {
      return const SizedBox.shrink();
    }
    final has = ref.watch(selectedSnapshotProvider) != null;
    VoidCallback? go(String k, String l) => has ? () => _fire(k, l) : null;
    return Glass(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const _BoxTitle('Try an event',
              'This uses simulated air, not a real purifier. Pick one and '
              'watch the selected room react.'),
          Wrap(
            spacing: Gap.s,
            runSpacing: Gap.s,
            children: [
              AirButton('Cooking', quiet: true, onTap: go('cooking', 'cooking')),
              AirButton('Incense', quiet: true, onTap: go('smoke', 'incense')),
              AirButton('Dust', quiet: true, onTap: go('dust', 'dust')),
            ],
          ),
          if (_done != null)
            Padding(
              padding: const EdgeInsets.only(top: Gap.m),
              child: Semantics(
                liveRegion: true,
                child: Text(_done!, style: context.type.bodyMedium),
              ),
            ),
        ],
      ),
    );
  }
}

// ----------------------------------------------------------------- account

/// Shown only when the app uses real accounts.
class AccountBox extends ConsumerStatefulWidget {
  const AccountBox({super.key});
  @override
  ConsumerState<AccountBox> createState() => _AccountBoxState();
}

class _AccountBoxState extends ConsumerState<AccountBox> {
  bool _busy = false;
  String? _error;

  Future<void> _out() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref.read(authServiceProvider).signOut();
    } catch (e) {
      if (mounted) {
        setState(() => _error = e is AuthException
            ? e.friendlyMessage
            : 'Could not sign out. Please try again.');
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final svc = ref.watch(authServiceProvider);
    if (!svc.requiresSignIn) return const SizedBox.shrink();
    final u = ref.watch(authUserProvider).value;
    return Glass(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _BoxTitle('Account', u?.email ?? u?.displayName ?? 'Signed in'),
          ErrorLine(_error),
          if (_error != null) const SizedBox(height: Gap.m),
          AirButton('Sign out', quiet: true, busy: _busy, onTap: _out),
        ],
      ),
    );
  }
}
