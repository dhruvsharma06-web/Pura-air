import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/models.dart';
import '../design/glass.dart';
import '../design/icons.dart';
import '../design/tokens.dart';
import '../state/providers.dart';
import '../widgets/common.dart';

class ControlScreen extends ConsumerWidget {
  const ControlScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(selectedSnapshotProvider);
    if (s == null) return const SizedBox.shrink();
    final c = s.controls;
    final act = ref.read(controlActionsProvider.notifier);
    final pending =
        ref.watch(controlActionsProvider)[s.deviceId]?.pending ?? false;
    const gutter = SizedBox(height: Gap.m, width: Gap.m);

    void pick(ControlMode m) {
      if (m == c.mode) return;
      HapticFeedback.selectionClick();
      act.setControls(s.deviceId, mode: m);
    }

    return ScreenBody(children: [
      if (!s.online) ...[
        StateBox(
          title: 'Device is offline',
          body: 'Your choice is saved and sent when ${s.name} reconnects.',
        ),
        gutter,
      ],
      _Now(s: s, pending: pending),
      gutter,
      for (final row in const [
        [ControlMode.smart, ControlMode.eco],
        [ControlMode.power, ControlMode.manual],
      ]) ...[
        IntrinsicHeight(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Expanded(
                child: _ModeTile(
                    mode: row[0],
                    active: s.modeNow == row[0],
                    onTap: () => pick(row[0])),
              ),
              gutter,
              Expanded(
                child: _ModeTile(
                    mode: row[1],
                    active: s.modeNow == row[1],
                    onTap: () => pick(row[1])),
              ),
            ],
          ),
        ),
        gutter,
      ],
      IntrinsicHeight(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Expanded(
              child: _Output(
                name: 'Fan',
                on: c.fan,
                note: _note(s.liveReport?.fan, c.fan, c.fan ? 'Cleaning' : 'Resting'),
                art: _SpinningFan(on: s.fanNow && s.online),
                onChanged: (v) => act.setControls(s.deviceId, fan: v),
              ),
            ),
            gutter,
            Expanded(
              child: _Output(
                name: 'Mist',
                on: c.mist,
                note: _note(
                    s.liveReport?.mist,
                    c.mist,
                    s.reading?.humidityPct == null
                        ? (c.mist ? 'Misting' : 'Off')
                        : 'Room at ${s.reading!.humidityPct!.round()}%'),
                art: _Symbol(PhosphorIconsRegular.drop, on: s.mistNow),
                onChanged: (v) => act.setControls(s.deviceId, mist: v),
              ),
            ),
          ],
        ),
      ),
      Padding(
        padding: const EdgeInsets.fromLTRB(Gap.s, Gap.m, Gap.s, 0),
        child: Text(
          c.mode == ControlMode.manual
              ? 'You are in charge until you pick another mode.'
              : 'Using a switch changes the mode to Manual.',
          style: context.type.bodySmall,
        ),
      ),
    ]);
  }
}

/// Tile note: says what the purifier really does when that differs from the
/// switch (which shows what was asked for).
String _note(bool? reported, bool asked, String usual) =>
    reported == null || reported == asked
        ? usual
        : 'Purifier still ${reported ? 'on' : 'off'}';

/// What to say while the unit has not done what was asked yet. It picks up a
/// new mode in about 3 s and reports its relays every 5 s.
String _waitingText(Snapshot s, Reported r) {
  final shows = '${r.mode == null ? '' : '${modeName(ControlMode.parse(r.mode))} mode, '}'
      '${_relays(r.fan, r.mist)}';
  final asked = s.controls.updatedAt;
  final waited = asked == null ? Duration.zero : r.at.difference(asked);
  if (waited < const Duration(seconds: 15)) return 'Sending to the purifier. It shows $shows.';
  return 'The purifier has not switched yet. It shows $shows. '
      'Check that it is on and connected to Wi-Fi.';
}

String _relays(bool fan, bool mist) => switch ((fan, mist)) {
      (true, true) => 'fan and mist on',
      (true, false) => 'fan on, mist off',
      (false, true) => 'fan off, mist on',
      _ => 'fan and mist off',
    };

String modeName(ControlMode m) => switch (m) {
      ControlMode.smart => 'Smart',
      ControlMode.eco => 'Eco',
      ControlMode.power => 'Power',
      ControlMode.manual => 'Manual',
    };

class _Now extends StatelessWidget {
  const _Now({required this.s, required this.pending});
  final Snapshot s;
  final bool pending;

  @override
  Widget build(BuildContext context) {
    final c = s.controls;
    final r = s.liveReport;
    final eta = s.forecast?.threshold?.etaMin;
    final limit = s.forecast?.threshold?.aqi;
    // The headline is what the purifier really does when it tells us.
    final line = switch ((s.fanNow, s.mistNow)) {
      (true, true) => 'Fan and mist are on',
      (true, false) => 'Fan is on',
      (false, true) => 'Mist is on',
      _ => 'Everything is resting',
    };
    final why = switch (c.mode) {
      ControlMode.smart => c.reason ?? 'Smart mode is watching the forecast.',
      ControlMode.eco => 'Fan runs, mist stays off.',
      ControlMode.power => 'Fan and mist run together.',
      ControlMode.manual => 'Set by you.',
    };
    return Semantics(
      liveRegion: true,
      child: Glass(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(line, style: context.type.headlineMedium),
            const SizedBox(height: Gap.xs),
            Text(pending ? 'Saving your choice' : why,
                style: context.type.bodyMedium),
            if (r != null) ...[
              const SizedBox(height: Gap.s),
              Text(
                s.awaitingDevice
                    ? _waitingText(s, r)
                    : 'Confirmed by the purifier'
                        '${r.mode == null ? '' : ': ${modeName(ControlMode.parse(r.mode))} mode'}.',
                style: context.type.labelLarge,
              ),
            ],
            if (eta != null && limit != null && eta > 0) ...[
              const SizedBox(height: Gap.s),
              Text(
                'AQI may reach $limit in about $eta minutes.',
                style: context.type.labelLarge,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _ModeTile extends StatelessWidget {
  const _ModeTile({
    required this.mode,
    required this.active,
    required this.onTap,
  });
  final ControlMode mode;
  final bool active;
  final VoidCallback onTap;

  String get _note => switch (mode) {
        ControlMode.smart => 'AI decides early',
        ControlMode.eco => 'Fan only',
        ControlMode.power => 'Fan and mist',
        ControlMode.manual => 'You decide',
      };

  IconData get _icon => switch (mode) {
        ControlMode.smart => PhosphorIconsRegular.pulse,
        ControlMode.eco => PhosphorIconsRegular.leaf,
        ControlMode.power => PhosphorIconsRegular.lightning,
        ControlMode.manual => PhosphorIconsRegular.slidersHorizontal,
      };

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    final fg = active ? t.onPick : t.ink;
    return Pressable(
      onTap: onTap,
      label: '${modeName(mode)} mode. $_note',
      selected: active,
      child: Glass(
        tint: active ? t.pick : null,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(_icon, size: 30, color: fg),
            const SizedBox(height: Gap.m),
            Text(modeName(mode),
                style: context.type.titleLarge!.copyWith(color: fg)),
            const SizedBox(height: 2),
            Text(
              _note,
              style: context.type.bodyMedium!
                  .copyWith(
                color: active ? t.onPick.withValues(alpha: .78) : t.inkSoft,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _Output extends StatelessWidget {
  const _Output({
    required this.name,
    required this.on,
    required this.note,
    required this.art,
    required this.onChanged,
  });
  final String name;
  final bool on;
  final String note;
  final Widget art;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) => Glass(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Flexible(
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: ExcludeSemantics(child: art),
                  ),
                ),
                Semantics(
                  label: name,
                  child: Switch(
                    value: on,
                    activeThumbColor: context.air.onAccent,
                    activeTrackColor: context.air.accent,
                    inactiveThumbColor: Colors.white,
                    inactiveTrackColor: context.air.inkFaint,
                    trackOutlineColor: const WidgetStatePropertyAll(
                        Colors.transparent),
                    onChanged: (v) {
                      HapticFeedback.selectionClick();
                      onChanged(v);
                    },
                  ),
                ),
              ],
            ),
            const SizedBox(height: Gap.m),
            Text(name, style: context.type.titleLarge),
            Text(note, style: context.type.bodyMedium),
          ],
        ),
      );
}

/// Plain symbol on a round base. Solid when running.
class _Symbol extends StatelessWidget {
  const _Symbol(this.icon, {required this.on});
  final IconData icon;
  final bool on;

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    return AnimatedContainer(
      duration: Motion.base,
      width: 56,
      height: 56,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: on ? t.pick : t.ink.withValues(alpha: t.isDark ? .10 : .06),
      ),
      child: Icon(icon, size: 28, color: on ? t.onPick : t.inkSoft),
    );
  }
}

class _SpinningFan extends StatefulWidget {
  const _SpinningFan({required this.on});
  final bool on;

  @override
  State<_SpinningFan> createState() => _SpinningFanState();
}

class _SpinningFanState extends State<_SpinningFan>
    with SingleTickerProviderStateMixin {
  late final _spin = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 1800));

  void _sync() {
    if (widget.on && !MediaQuery.disableAnimationsOf(context)) {
      if (!_spin.isAnimating) _spin.repeat();
    } else {
      _spin.stop();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(_SpinningFan old) {
    super.didUpdateWidget(old);
    _sync();
  }

  @override
  void dispose() {
    _spin.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => RotationTransition(
        turns: _spin,
        child: _Symbol(PhosphorIconsRegular.fan, on: widget.on),
      );
}
