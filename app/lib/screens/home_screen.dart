import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/models.dart';
import '../design/air_stage.dart';
import '../design/glass.dart';
import '../design/tokens.dart';
import '../state/providers.dart';
import '../widgets/cause_art.dart';
import '../widgets/common.dart';
import '../widgets/visuals.dart';

class HomeScreen extends ConsumerWidget {
  const HomeScreen({super.key, required this.onOpenForecast});
  final VoidCallback onOpenForecast;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(selectedSnapshotProvider);
    if (s == null) return const SizedBox.shrink();
    final r = s.reading;
    if (r == null || s.aqi == null) {
      return ScreenBody(
        top: 92,
        children: [
          StateBox(
            title: 'Waiting for the first reading',
            body:
                '${s.name} has not sent any air data yet. '
                'Check that it is plugged in and on Wi-Fi.',
          ),
        ],
      );
    }
    final h =
        ref
            .watch(historyForProvider((s.deviceId, HistoryRange.hour)))
            .value
            ?.points ??
        const <HistoryPoint>[];
    final t = context.air;
    final co2 = r.co2Ppm;
    const gutter = SizedBox(height: Gap.m, width: Gap.m);

    Widget pair(Widget a, Widget b) => IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Expanded(child: a),
          gutter,
          Expanded(child: b),
        ],
      ),
    );

    return ScreenBody(
      top: 68,
      children: [
        _Hero(s: s),
        pair(
          MetricBox(
            name: 'PM2.5',
            value: r.pm25.round().toString(),
            unit: 'µg/m³',
            note: s.aqi!.dominant == 'pm25' ? 'Main pollutant' : 'Fine dust',
            color: t.airFor(s.aqi!.value),
            points: [for (final p in h) p.pm25],
            onTap: onOpenForecast,
          ),
          MetricBox(
            name: 'CO2',
            value: co2?.toString(),
            unit: 'ppm',
            note: co2 == null
                ? null
                : co2 < 1000
                ? 'Fresh'
                : (co2 < 1500 ? 'Stuffy' : 'Ventilate'),
            color: co2 == null || co2 < 1000
                ? t.accent
                : (co2 < 1500 ? t.air[2] : t.air[3]),
            points: [for (final p in h) ?p.co2Ppm],
          ),
        ),
        gutter,
        pair(
          MetricBox(
            name: 'Temperature',
            value: r.temperatureC?.toStringAsFixed(1),
            unit: '°C',
            note: switch (r.temperatureC) {
              null => null,
              < 23 => 'Cool',
              <= 28 => 'Comfortable',
              _ => 'Warm',
            },
            color: t.ink,
            points: [for (final p in h) ?p.temperatureC],
          ),
          MetricBox(
            name: 'Humidity',
            value: r.humidityPct?.round().toString(),
            unit: '%',
            note: switch (r.humidityPct) {
              null => null,
              < 40 => 'Dry',
              <= 60 => 'Comfortable',
              _ => 'Humid',
            },
            color: t.ink,
            points: [for (final p in h) ?p.humidityPct],
          ),
        ),
        gutter,
        _CauseBox(s: s),
        gutter,
        Glass(
          child: Row(
            children: [
              MetricValue('PM10', r.pm10.round().toString(), 'µg/m³'),
              const SizedBox(width: Gap.xl),
              Expanded(
                child: SizeMix(pm25: r.pm25, pm10: r.pm10),
              ),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(Gap.s, Gap.l, Gap.s, 0),
          child: Text(
            'AQI uses India\'s CPCB bands on the latest reading, '
            'updated ${agoText(r.ts)}. Lines show the past hour.',
            textAlign: TextAlign.center,
            style: context.type.bodySmall,
          ),
        ),
      ],
    );
  }
}

class _Hero extends StatelessWidget {
  const _Hero({required this.s});
  final Snapshot s;

  String get _line {
    if (!s.online) {
      return 'Last seen ${s.lastSeen == null ? 'a while ago' : agoText(s.lastSeen!)}';
    }
    return switch (s.forecast?.trend) {
      Trend.rising => 'Rising',
      Trend.falling => 'Clearing',
      Trend.steady => 'Steady',
      _ => 'Learning this room',
    };
  }

  @override
  Widget build(BuildContext context) {
    final a = s.aqi!;
    final t = context.air;
    final still = MediaQuery.disableAnimationsOf(context);
    return LayoutBuilder(
      builder: (context, box) => SizedBox(
        height: DeviceStage.heightFor(box.maxWidth + Gap.edge * 2),
        child: Stack(
          clipBehavior: Clip.none,
          children: [
            // Bleeds to the screen edges.
            Positioned(
              left: -Gap.edge,
              right: -Gap.edge,
              top: 0,
              bottom: 0,
              child: DeviceStage(
                aqi: a.value,
                fan: s.controls.fan,
                mist: s.controls.mist,
                online: s.online,
                child: Semantics(
                  container: true,
                  label:
                      'Air quality index ${a.value}, '
                      '${a.category.label}. $_line',
                  excludeSemantics: true,
                  child: MediaQuery.withClampedTextScaling(
                    maxScaleFactor: 1.15,
                    child: Column(
                      children: [
                        TweenAnimationBuilder<double>(
                          tween: Tween(end: a.value.toDouble()),
                          duration: still
                              ? Duration.zero
                              : const Duration(milliseconds: 700),
                          curve: Curves.easeOutQuart,
                          builder: (_, v, _) => Text(
                            '${v.round()}',
                            style: context.type.displayLarge,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text.rich(
                          TextSpan(
                            children: [
                              TextSpan(
                                text: a.category.label,
                                style: context.type.titleMedium,
                              ),
                              TextSpan(
                                text: '   $_line',
                                style: context.type.titleMedium!.copyWith(
                                  color: t.inkFaint,
                                  fontVariations: const [
                                    FontVariation('wght', 450),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _CauseBox extends StatelessWidget {
  const _CauseBox({required this.s});
  final Snapshot s;

  @override
  Widget build(BuildContext context) {
    final c = s.cause;
    final unsure = c == null || c.uncertain || c.label == CauseLabel.unknown;
    final body = c == null
        ? 'More readings are needed before a cause can be named.'
        : unsure
        ? 'The signs do not point clearly to one cause.'
        : c.explanation ?? 'Based on how the readings move together.';
    final demo = s.source == DataSource.simulator;
    return Glass(
      child: Row(
        children: [
          CauseArt(
            label: c?.label ?? CauseLabel.unknown,
            confidence: c?.confidence ?? 0,
            uncertain: unsure,
            size: 72,
          ),
          const SizedBox(width: Gap.l),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  unsure ? 'Cause not sure yet' : causeName(c.label),
                  style: context.type.titleLarge,
                ),
                const SizedBox(height: Gap.xs),
                Text(body, style: context.type.bodyMedium),
                // Quiet air is not a guess, so it carries no score.
                if (!unsure && c.label != CauseLabel.normal) ...[
                  const SizedBox(height: Gap.xs),
                  Text(
                    '${(c.confidence * 100).round()}% sure'
                    '${demo ? ', simulated' : ''}',
                    style: context.type.bodySmall,
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}
