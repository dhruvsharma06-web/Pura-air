import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:pura_air/design/icons.dart';

import '../data/air_repository.dart';
import '../data/models.dart';
import '../design/glass.dart';
import '../design/tokens.dart';
import '../state/providers.dart';

extension AirContext on BuildContext {
  TextTheme get type => Theme.of(this).textTheme;
  AirTokens get air => AirTokens.of(this);
}

String causeName(CauseLabel c) => switch (c) {
      CauseLabel.normal => 'Nothing unusual',
      CauseLabel.cooking => 'Cooking',
      CauseLabel.smoke => 'Incense or smoke',
      CauseLabel.dust => 'Dust from cleaning',
      CauseLabel.outdoor => 'Air from outside',
      CauseLabel.unknown => 'Not sure yet',
    };

String agoText(DateTime ts) {
  final d = DateTime.now().toUtc().difference(ts.toUtc());
  if (d.inSeconds < 60) return 'just now';
  if (d.inMinutes < 60) return '${d.inMinutes} min ago';
  if (d.inHours < 24) return '${d.inHours} h ago';
  return '${d.inDays} d ago';
}

/// Scroll body with room for the top pill and the floating strip.
class ScreenBody extends StatelessWidget {
  const ScreenBody({super.key, required this.children, this.top = 76});
  final List<Widget> children;
  final double top;

  @override
  Widget build(BuildContext context) {
    final pad = MediaQuery.paddingOf(context);
    // Content dissolves under the floating pills instead of sliding behind
    // them. A mask is the only way to do this over a changing backdrop without
    // a coloured band; a gradient overlay would have to guess the backdrop.
    final from = pad.top + 18, to = pad.top + 70;
    return ShaderMask(
      blendMode: BlendMode.dstIn,
      shaderCallback: (r) => LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: const [Color(0x00000000), Color(0x00000000), Color(0xFF000000)],
        stops: [0, from / r.height, to / r.height],
      ).createShader(r),
      child: ScrollConfiguration(
        // A plain bounce. The Android stretch warps the glass.
        behavior:
            ScrollConfiguration.of(context).copyWith(overscroll: false),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 560),
            child: ListView(
              physics: const BouncingScrollPhysics(
                  parent: AlwaysScrollableScrollPhysics()),
              padding: EdgeInsets.fromLTRB(
                  Gap.edge, pad.top + top, Gap.edge, pad.bottom + Gap.strip),
              children: children,
            ),
          ),
        ),
      ),
    );
  }
}

/// Device switcher and live status, pinned at the top of every screen.
class TopPill extends ConsumerWidget {
  const TopPill({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(selectedSnapshotProvider);
    final link = ref.watch(connectionStatusProvider).value;
    final t = context.air;
    if (s == null) return const SizedBox(height: 48);
    final (String status, Color dot) = switch ((link, s.online, s.source)) {
      (ConnectionStatus.offline, _, _) => ('No connection', t.danger),
      (_, false, _) => ('Device offline', t.danger),
      (ConnectionStatus.stale, _, _) => ('Reconnecting', t.air[2]),
      (_, _, DataSource.simulator) => ('Simulated', t.inkFaint),
      _ => ('Live', t.air[0]),
    };
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Flexible(
          child: Pressable(
            label: 'Switch device. Now ${s.name}',
            onTap: () => showDevicePicker(context),
            child: Glass(
              strong: true,
              floating: true,
              radius: 24,
              padding: const EdgeInsets.symmetric(horizontal: Gap.l),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 48),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Flexible(
                      child: Text(
                        s.name,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: context.type.titleMedium,
                      ),
                    ),
                    const SizedBox(width: Gap.s),
                    Icon(PhosphorIconsBold.caretDown,
                        size: 14, color: t.inkSoft),
                  ],
                ),
              ),
            ),
          ),
        ),
        const SizedBox(width: Gap.s),
        Flexible(
          child: Glass(
            strong: true,
            floating: true,
            radius: 24,
            padding: const EdgeInsets.symmetric(horizontal: Gap.l),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: 48),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(
                    width: 9,
                    height: 9,
                    decoration:
                        BoxDecoration(color: dot, shape: BoxShape.circle),
                  ),
                  const SizedBox(width: Gap.s),
                  Flexible(
                    child: Text(
                      status,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: context.type.labelMedium,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}

Future<T?> showGlassSheet<T>(BuildContext context, WidgetBuilder builder) =>
    showModalBottomSheet<T>(
      context: context,
      backgroundColor: Colors.transparent,
      elevation: 0,
      barrierColor: Colors.black.withValues(alpha: .28),
      isScrollControlled: true,
      useSafeArea: true,
      builder: (c) => Padding(
        padding: EdgeInsets.fromLTRB(
            Gap.m, Gap.xl, Gap.m, Gap.l + MediaQuery.viewInsetsOf(c).bottom),
        child: Center(
          heightFactor: 1,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 540),
            child: Builder(
              builder: (_) => Glass(
                strong: true,
                floating: true,
                radius: 32,
                padding:
                    const EdgeInsets.fromLTRB(Gap.xl, Gap.m, Gap.xl, Gap.xl),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Center(
                      child: Container(
                        width: 38,
                        height: 5,
                        decoration: BoxDecoration(
                          color: c.air.inkFaint.withValues(alpha: .5),
                          borderRadius: BorderRadius.circular(3),
                        ),
                      ),
                    ),
                    const SizedBox(height: Gap.l),
                    Flexible(child: SingleChildScrollView(child: builder(c))),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );

void showDevicePicker(BuildContext context) {
  showGlassSheet<void>(context, (_) {
    return Consumer(builder: (c, ref, _) {
      final list = ref.watch(devicesProvider).value ?? const <Snapshot>[];
      final current = ref.watch(selectedSnapshotProvider)?.deviceId;
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text('Your rooms', style: c.type.titleLarge),
          const SizedBox(height: Gap.s),
          for (final s in list)
            Pressable(
              label: s.name,
              selected: s.deviceId == current,
              onTap: () {
                ref
                    .read(selectedDeviceIdProvider.notifier)
                    .select(s.deviceId);
                Navigator.of(c).pop();
              },
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 14),
                child: Row(
                  children: [
                    AqiDot(s.aqi?.value),
                    const SizedBox(width: Gap.m),
                    Expanded(child: Text(s.name, style: c.type.titleMedium)),
                    Text(
                      s.aqi == null ? 'No data' : '${s.aqi!.value}',
                      style: c.type.titleMedium,
                    ),
                    const SizedBox(width: Gap.m),
                    Icon(
                      s.deviceId == current
                          ? PhosphorIconsFill.checkCircle
                          : PhosphorIconsRegular.circle,
                      color: s.deviceId == current
                          ? c.air.accent
                          : c.air.inkFaint,
                    ),
                  ],
                ),
              ),
            ),
        ],
      );
    });
  });
}

class AqiDot extends StatelessWidget {
  const AqiDot(this.aqi, {super.key, this.size = 14});
  final int? aqi;
  final double size;

  @override
  Widget build(BuildContext context) => Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: aqi == null
              ? context.air.inkFaint.withValues(alpha: .4)
              : context.air.airFor(aqi!),
        ),
      );
}

/// Empty and error messages in one shape, so no screen forgets one.
class StateBox extends StatelessWidget {
  const StateBox({
    super.key,
    required this.title,
    required this.body,
    this.action,
    this.onAction,
    this.art,
  });
  final String title;
  final String body;
  final String? action;
  final VoidCallback? onAction;
  final Widget? art;

  @override
  Widget build(BuildContext context) => Glass(
        padding: const EdgeInsets.all(Gap.xl),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (art != null) ...[art!, const SizedBox(height: Gap.l)],
            Text(title, style: context.type.titleLarge),
            const SizedBox(height: Gap.s),
            Text(body, style: context.type.bodyMedium),
            if (action != null) ...[
              const SizedBox(height: Gap.l),
              AirButton(action!, onTap: onAction),
            ],
          ],
        ),
      );
}

class AirButton extends StatelessWidget {
  const AirButton(
    this.text, {
    super.key,
    required this.onTap,
    this.quiet = false,
    this.danger = false,
    this.busy = false,
  });
  final String text;
  final VoidCallback? onTap;
  final bool quiet, danger, busy;

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    final bg = quiet
        ? t.ink.withValues(alpha: t.isDark ? .10 : .07)
        : (danger ? t.danger : t.pick);
    final fg = quiet
        ? (danger ? t.danger : t.ink)
        : (danger
            ? (t.isDark ? const Color(0xFF2A0E0C) : Colors.white)
            : t.onPick);
    final off = onTap == null || busy;
    return Pressable(
      label: text,
      onTap: off ? null : onTap,
      child: Opacity(
        opacity: off ? .55 : 1,
        child: Container(
          constraints: const BoxConstraints(minHeight: 50),
          alignment: Alignment.center,
          padding: const EdgeInsets.symmetric(
              horizontal: Gap.xl, vertical: Gap.m),
          decoration: ShapeDecoration(
            color: bg,
            shape: RoundedSuperellipseBorder(
                borderRadius: BorderRadius.circular(20)),
          ),
          child: busy
              ? SizedBox(
                  width: 20,
                  height: 20,
                  child:
                      CircularProgressIndicator(strokeWidth: 2.4, color: fg),
                )
              : Text(
                  text,
                  textAlign: TextAlign.center,
                  style: context.type.labelLarge!.copyWith(color: fg),
                ),
        ),
      ),
    );
  }
}

/// Segmented choice used for ranges and modes.
class Choice<T> extends StatelessWidget {
  const Choice({
    super.key,
    required this.value,
    required this.options,
    required this.onChanged,
  });
  final T value;
  final Map<T, String> options;
  final ValueChanged<T> onChanged;

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: ShapeDecoration(
        color: t.ink.withValues(alpha: t.isDark ? .10 : .07),
        shape: RoundedSuperellipseBorder(
            borderRadius: BorderRadius.circular(20)),
      ),
      child: Row(
        children: [
          for (final e in options.entries)
            Expanded(
              child: Pressable(
                label: e.value,
                selected: e.key == value,
                onTap: () => onChanged(e.key),
                child: AnimatedContainer(
                  duration: Motion.base,
                  curve: Motion.ease,
                  constraints: const BoxConstraints(minHeight: 48),
                  alignment: Alignment.center,
                  decoration: ShapeDecoration(
                    color: e.key == value
                        ? (t.isDark ? const Color(0xFF51575A) : Colors.white)
                        : Colors.transparent,
                    shape: RoundedSuperellipseBorder(
                        borderRadius: BorderRadius.circular(16)),
                  ),
                  child: Text(
                    e.value,
                    style: context.type.labelLarge!.copyWith(
                        color: e.key == value ? t.ink : t.inkSoft),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}
