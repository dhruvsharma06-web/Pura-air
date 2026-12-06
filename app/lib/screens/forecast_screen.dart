import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart' show DateFormat;

import '../data/air_repository.dart';
import '../data/models.dart';
import '../data/naqi.dart';
import '../design/glass.dart';
import '../design/tokens.dart';
import '../state/providers.dart';
import '../widgets/cause_art.dart';
import '../widgets/common.dart';
import '../widgets/visuals.dart';

class ForecastScreen extends ConsumerStatefulWidget {
  const ForecastScreen({super.key});

  @override
  ConsumerState<ForecastScreen> createState() => _ForecastScreenState();
}

class _ForecastScreenState extends ConsumerState<ForecastScreen> {
  HistoryRange _range = HistoryRange.day;

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(selectedSnapshotProvider);
    if (s == null) return const SizedBox.shrink();
    const gutter = SizedBox(height: Gap.m);
    return ScreenBody(
      children: [
        _NextHour(s: s),
        gutter,
        _Why(s: s),
        gutter,
        Glass(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('Past air', style: context.type.titleLarge),
              const SizedBox(height: Gap.m),
              Choice<HistoryRange>(
                value: _range,
                options: const {
                  HistoryRange.hour: '1 hour',
                  HistoryRange.day: '24 hours',
                  HistoryRange.week: '7 days',
                },
                onChanged: (v) => setState(() => _range = v),
              ),
              const SizedBox(height: Gap.l),
              _Past(id: s.deviceId, range: _range),
            ],
          ),
        ),
      ],
    );
  }
}

class _NextHour extends ConsumerWidget {
  const _NextHour({required this.s});
  final Snapshot s;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final f = s.forecast, r = s.reading;
    if (f == null || r == null || f.points.isEmpty) {
      return const StateBox(
        title: 'Learning this room',
        body: 'The forecast starts after about 15 minutes of readings.',
      );
    }
    final offline = !s.online;
    // Compare two server times (latest reading vs forecast), never the phone
    // clock, so a phone with a wrong clock cannot hide a good forecast.
    final latest = s.reading?.ts ?? s.lastSeen;
    final old =
        latest != null &&
        latest.toUtc().difference(f.generatedAt.toUtc()) >
            const Duration(minutes: 10);
    if (offline || old) {
      return StateBox(
        title: offline
            ? 'Forecast paused — device offline'
            : 'Forecast is out of date',
        body: offline
            ? 'It will update when the device is back online.'
            : 'A new forecast will show up soon.',
      );
    }
    final t = context.air;
    final hist =
        ref
            .watch(historyForProvider((s.deviceId, HistoryRange.hour)))
            .value
            ?.points ??
        const <HistoryPoint>[];
    // Everything here is India AQI (CPCB), the same number as the home screen.
    final nowAqi = s.aqi?.value ?? naqi(r.pm25, r.pm10).value;
    final past =
        [
            for (final p in hist)
              (p.ts.difference(r.ts).inSeconds / 60, p.aqiValue),
          ].where((e) => e.$1 >= -60 && e.$1 < 0).toList()
          ..add((0.0, nowAqi.toDouble()));
    final steps = aheadSteps(f.points, pm25: r.pm25, pm10: r.pm10);
    final last = steps.last;
    final line = switch (f.trend) {
      Trend.rising => 'Likely to rise',
      Trend.falling => 'Likely to clear',
      _ => 'Likely to hold steady',
    };
    return Glass(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(line, style: context.type.headlineMedium),
          const SizedBox(height: Gap.xs),
          Text(
            last.low == last.high
                ? 'AQI may be about ${last.aqi} in ${last.h} minutes.'
                : 'AQI may be ${last.low} to ${last.high} in ${last.h} minutes.',
            style: context.type.bodyMedium,
          ),
          const SizedBox(height: Gap.l),
          Semantics(
            label:
                'AQI chart. Now $nowAqi. '
                '${steps.map((p) => 'In ${p.h} minutes ${p.aqi}').join('. ')}.',
            child: SizedBox(
              height: 210,
              child: RepaintBoundary(
                child: CustomPaint(
                  painter: _FanPainter(past, steps, t, context.type),
                ),
              ),
            ),
          ),
          const SizedBox(height: Gap.l),
          Row(
            children: [
              for (var i = 0; i < steps.length; i++) ...[
                if (i > 0) Container(width: 1, height: 44, color: t.hairline),
                Expanded(child: _Step(p: steps[i])),
              ],
            ],
          ),
          const SizedBox(height: Gap.l),
          Text(f.trustLine, style: context.type.bodySmall),
        ],
      ),
    );
  }
}

extension on Forecast {
  String get trustLine {
    final from = trainedOn?.trim() ?? '';
    return from.isEmpty
        ? 'Shaded area is the likely range.'
        : 'Shaded area is the likely range. Based on $from.';
  }
}

/// One forecast step in AQI: the model's value and its likely range.
typedef Ahead = ({int h, int aqi, int low, int high});

/// Forecast points as AQI. The model forecasts PM2.5; the AQI uses the same
/// rule as the model (PM10 = PM2.5 + today's coarse dust), so the middle value
/// is exactly the model's own AQI and the range comes from its PM2.5 range.
@visibleForTesting
List<Ahead> aheadSteps(
  List<ForecastPoint> points, {
  required double pm25,
  required double pm10,
}) {
  final coarse = math.max(0.0, pm10 - pm25);
  int aqiOf(double pm) =>
      naqi(math.max(0.0, pm), math.max(0.0, pm) + coarse).value;
  return [
    for (final p in points)
      (
        h: p.horizonMin,
        aqi: p.aqi,
        low: math.min(aqiOf(p.pm25Low), p.aqi),
        high: math.max(aqiOf(p.pm25High), p.aqi),
      ),
  ];
}

extension on HistoryPoint {
  double get aqiValue => (aqi ?? naqi(pm25, pm10).value).toDouble();
}

class _Step extends StatelessWidget {
  const _Step({required this.p});
  final Ahead p;

  @override
  Widget build(BuildContext context) => FittedBox(
    fit: BoxFit.scaleDown,
    child: Column(
      children: [
        Text('${p.h} min', style: context.type.labelMedium),
        const SizedBox(height: 2),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            AqiDot(p.aqi, size: 10),
            const SizedBox(width: 6),
            Text('${p.aqi}', style: context.type.titleLarge),
          ],
        ),
      ],
    ),
  );
}

/// Past hour as a line, next hour as a widening band.
class _FanPainter extends CustomPainter {
  _FanPainter(this.past, this.future, this.t, this.type);
  final List<(double, double)> past;
  final List<Ahead> future;
  final AirTokens t;
  final TextTheme type;

  @override
  void paint(Canvas c, Size s) {
    const left = 30.0, bottom = 22.0;
    final plot = Rect.fromLTRB(left, 6, s.width - 4, s.height - bottom);
    final hi = [
      ...past.map((e) => e.$2),
      ...future.map((e) => e.high.toDouble()),
      50.0,
    ].reduce(math.max);
    final step = niceStep(hi / 3);
    final top = (hi / step).ceil() * step;
    double x(double m) => plot.left + (m + 60) / 120 * plot.width;
    double y(double v) => plot.bottom - v / top * plot.height;

    void label(String text, Offset at, {bool right = false, bool mid = false}) {
      final p = TextPainter(
        text: TextSpan(text: text, style: type.bodySmall),
        textDirection: TextDirection.ltr,
      )..layout();
      p.paint(
        c,
        at - Offset(right ? p.width : (mid ? p.width / 2 : 0), p.height / 2),
      );
      p.dispose();
    }

    final grid = Paint()
      ..color = t.hairline
      ..strokeWidth = 1;
    for (var v = 0.0; v <= top + .1; v += step) {
      c.drawLine(Offset(plot.left, y(v)), Offset(plot.right, y(v)), grid);
      label('${v.round()}', Offset(left - 8, y(v)), right: true);
    }
    final base = s.height - 8;
    label('1 h ago', Offset(plot.left, base));
    label('Now', Offset(x(0), base), mid: true);
    label('+1 h', Offset(plot.right, base), right: true);

    // Band.
    final now = past.last.$2;
    final up = [Offset(x(0), y(now))], low = [Offset(x(0), y(now))];
    final mid = [Offset(x(0), y(now))];
    for (final p in future) {
      final m = p.h.toDouble();
      up.add(Offset(x(m), y(p.high.toDouble())));
      low.add(Offset(x(m), y(p.low.toDouble())));
      mid.add(Offset(x(m), y(p.aqi.toDouble())));
    }
    final band = smoothPath(up)
      ..lineTo(low.last.dx, low.last.dy)
      ..extendWithPath(smoothPath(low.reversed.toList()), Offset.zero)
      ..close();
    c.drawPath(band, Paint()..color = t.accent.withValues(alpha: .20));

    c.drawLine(
      Offset(x(0), plot.top),
      Offset(x(0), plot.bottom),
      Paint()
        ..color = t.inkFaint.withValues(alpha: .6)
        ..strokeWidth = 1,
    );
    final stroke = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.6
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    if (past.length > 1) {
      c.drawPath(
        smoothPath([for (final e in past) Offset(x(e.$1), y(e.$2))]),
        stroke..color = t.ink,
      );
    }
    for (final m in smoothPath(mid).computeMetrics()) {
      for (var d = 0.0; d < m.length; d += 9) {
        c.drawPath(m.extractPath(d, d + 5), stroke..color = t.accent);
      }
    }
    for (final o in mid.skip(1)) {
      c.drawCircle(o, 6, Paint()..color = t.solid);
      c.drawCircle(o, 4.2, Paint()..color = t.accent);
    }
    c.drawCircle(mid.first, 5, Paint()..color = t.ink);
  }

  @override
  bool shouldRepaint(_FanPainter o) =>
      !listEquals(o.past, past) || !listEquals(o.future, future) || o.t != t;
}

double niceStep(double raw) {
  final p = math.pow(10, (math.log(raw) / math.ln10).floor()).toDouble();
  final f = raw / p;
  return (f <= 1 ? 1 : (f <= 2 ? 2 : (f <= 5 ? 5 : 10))) * p;
}

class _Why extends StatelessWidget {
  const _Why({required this.s});
  final Snapshot s;

  @override
  Widget build(BuildContext context) {
    final c = s.cause;
    if (c == null) {
      return const StateBox(
        title: 'No cause yet',
        body: 'More readings are needed before a cause can be named.',
      );
    }
    final unsure = c.uncertain || c.label == CauseLabel.unknown;
    final t = context.air;
    final rows = [
      for (final k in const [
        CauseLabel.normal,
        CauseLabel.cooking,
        CauseLabel.smoke,
        CauseLabel.dust,
        CauseLabel.outdoor,
      ])
        (k, c.probabilities[k.name] ?? 0.0),
    ]..sort((a, b) => b.$2.compareTo(a.$2));
    final shown = rows.where((e) => e.$2 >= .10).toList();
    return Glass(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              CauseArt(
                label: c.label,
                confidence: c.confidence,
                uncertain: unsure,
                size: 72,
              ),
              const SizedBox(width: Gap.l),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      unsure ? 'Not sure yet' : causeName(c.label),
                      style: context.type.titleLarge,
                    ),
                    const SizedBox(height: 2),
                    Text(
                      unsure
                          ? 'The signs do not point clearly to one cause.'
                          : c.explanation ?? 'Based on recent readings.',
                      style: context.type.bodyMedium,
                    ),
                  ],
                ),
              ),
            ],
          ),
          if (c.label != CauseLabel.normal || unsure)
            const SizedBox(height: Gap.l),
          if (c.label != CauseLabel.normal || unsure)
            for (final (k, p) in shown)
              Padding(
                padding: const EdgeInsets.only(top: Gap.s),
                child: Semantics(
                  label: '${causeName(k)} ${(p * 100).round()} percent',
                  excludeSemantics: true,
                  child: Row(
                    children: [
                      SizedBox(
                        width: 138,
                        child: Text(
                          causeName(k),
                          style: context.type.labelMedium,
                        ),
                      ),
                      Expanded(
                        child: ClipRRect(
                          borderRadius: BorderRadius.circular(5),
                          child: LinearProgressIndicator(
                            value: p.clamp(0.0, 1.0),
                            minHeight: 10,
                            color: k == c.label && !unsure
                                ? t.accent
                                : t.inkFaint.withValues(alpha: .6),
                            backgroundColor: t.ink.withValues(alpha: .08),
                          ),
                        ),
                      ),
                      ConstrainedBox(
                        constraints: const BoxConstraints(minWidth: 44),
                        child: Text(
                          '${(p * 100).round()}%',
                          textAlign: TextAlign.end,
                          style: context.type.labelMedium,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
        ],
      ),
    );
  }
}

class _Past extends ConsumerWidget {
  const _Past({required this.id, required this.range});
  final String id;
  final HistoryRange range;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final h = ref.watch(historyForProvider((id, range)));
    if (h.hasError && !h.hasValue) {
      final e = h.error;
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            e is ApiException ? e.friendlyMessage : 'History did not load.',
            style: context.type.bodyMedium,
          ),
          const SizedBox(height: Gap.m),
          AirButton(
            'Try again',
            quiet: true,
            onTap: () => ref.invalidate(historyForProvider((id, range))),
          ),
        ],
      );
    }
    final pts = h.value?.points;
    if (pts == null) {
      return const SizedBox(
        height: 190,
        child: Center(child: Text('Loading history')),
      );
    }
    if (pts.length < 2) {
      return Text(
        'No readings in this period yet.',
        style: context.type.bodyMedium,
      );
    }
    final peak = pts.reduce((a, b) => a.aqiValue >= b.aqiValue ? a : b);
    final mean =
        pts.map((e) => e.aqiValue).reduce((a, b) => a + b) / pts.length;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          'AQI averaged ${mean.round()}, peak ${peak.aqiValue.round()} at '
          '${_fmt(peak.ts, range)}.',
          style: context.type.bodyMedium,
        ),
        const SizedBox(height: Gap.m),
        _PastChart(points: pts, range: range),
      ],
    );
  }
}

String _fmt(DateTime ts, HistoryRange r) {
  final l = ts.toLocal();
  return r == HistoryRange.week
      ? DateFormat('EEE d MMM, h a').format(l)
      : DateFormat('h:mm a').format(l);
}

class _PastChart extends StatefulWidget {
  const _PastChart({required this.points, required this.range});
  final List<HistoryPoint> points;
  final HistoryRange range;

  @override
  State<_PastChart> createState() => _PastChartState();
}

class _PastChartState extends State<_PastChart> {
  double? _touch;
  Timer? _hide;

  void _clear() {
    _hide?.cancel();
    _hide = null;
    if (_touch != null) setState(() => _touch = null);
  }

  /// Keeps the readout up for a moment after a tap.
  void _clearSoon() {
    _hide?.cancel();
    _hide = Timer(const Duration(seconds: 2), () {
      if (mounted) _clear();
    });
  }

  @override
  void dispose() {
    _hide?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final pts = widget.points;
    HistoryPoint? hit;
    if (_touch != null) {
      final a = pts.first.ts.millisecondsSinceEpoch;
      final b = pts.last.ts.millisecondsSinceEpoch;
      final at = a + (b - a) * _touch!;
      hit = pts.reduce(
        (p, q) =>
            (p.ts.millisecondsSinceEpoch - at).abs() <=
                (q.ts.millisecondsSinceEpoch - at).abs()
            ? p
            : q,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 22),
          child: Text(
            hit == null
                ? 'Touch the chart to read a point'
                : '${_fmt(hit.ts, widget.range)}:  AQI ${hit.aqiValue.round()}'
                      '  (PM2.5 ${hit.pm25.round()} µg/m³)',
            style: hit == null
                ? context.type.bodySmall
                : context.type.labelMedium!.copyWith(color: context.air.ink),
          ),
        ),
        LayoutBuilder(
          builder: (context, box) {
            void move(Offset o) {
              _hide?.cancel();
              setState(
                () => _touch =
                    ((o.dx - _PastPainter.left) /
                            (box.maxWidth - _PastPainter.left - 4))
                        .clamp(0.0, 1.0),
              );
            }

            return GestureDetector(
              onTapDown: (d) => move(d.localPosition),
              onTapUp: (_) => _clearSoon(),
              onTapCancel: _clearSoon,
              onHorizontalDragStart: (d) => move(d.localPosition),
              onHorizontalDragUpdate: (d) => move(d.localPosition),
              onHorizontalDragEnd: (_) => _clear(),
              onHorizontalDragCancel: _clear,
              child: SizedBox(
                height: 190,
                child: CustomPaint(
                  painter: _PastPainter(
                    pts,
                    hit,
                    widget.range,
                    context.air,
                    context.type,
                  ),
                ),
              ),
            );
          },
        ),
      ],
    );
  }
}

class _PastPainter extends CustomPainter {
  _PastPainter(this.pts, this.hit, this.range, this.t, this.type);
  final List<HistoryPoint> pts;
  final HistoryPoint? hit;
  final HistoryRange range;
  final AirTokens t;
  final TextTheme type;
  static const left = 30.0;

  @override
  void paint(Canvas c, Size s) {
    final plot = Rect.fromLTRB(left, 8, s.width - 4, s.height - 22);
    final a = pts.first.ts.millisecondsSinceEpoch;
    final b = pts.last.ts.millisecondsSinceEpoch;
    final hi = math.max(50.0, pts.map((e) => e.aqiValue).reduce(math.max));
    final step = niceStep(hi / 3);
    final top = (hi / step).ceil() * step;
    double x(DateTime d) =>
        plot.left +
        (d.millisecondsSinceEpoch - a) / math.max(1, b - a) * plot.width;
    double y(double v) => plot.bottom - v / top * plot.height;

    TextPainter tp(String s) => TextPainter(
      text: TextSpan(text: s, style: type.bodySmall),
      textDirection: TextDirection.ltr,
    )..layout();

    final grid = Paint()
      ..color = t.hairline
      ..strokeWidth = 1;
    for (var v = 0.0; v <= top + .1; v += step) {
      c.drawLine(Offset(plot.left, y(v)), Offset(plot.right, y(v)), grid);
      final p = tp('${v.round()}');
      p.paint(c, Offset(left - 8 - p.width, y(v) - p.height / 2));
      p.dispose();
    }
    String axis(DateTime d) => range == HistoryRange.week
        ? DateFormat('EEE').format(d.toLocal())
        : DateFormat('h a').format(d.toLocal());
    for (final f in const [0.0, .5, 1.0]) {
      final d = DateTime.fromMillisecondsSinceEpoch((a + (b - a) * f).round());
      final p = tp(
        range == HistoryRange.hour ? DateFormat('h:mm').format(d) : axis(d),
      );
      p.paint(
        c,
        Offset(plot.left + plot.width * f - p.width * f, s.height - 16),
      );
      p.dispose();
    }

    // Break the line where the device was offline instead of bridging it.
    final gap = Duration(
      milliseconds: math.max(180000, (b - a) ~/ math.max(1, pts.length) * 4),
    );
    final runs = <List<Offset>>[[]];
    for (var i = 0; i < pts.length; i++) {
      if (i > 0 && pts[i].ts.difference(pts[i - 1].ts) > gap) runs.add([]);
      runs.last.add(Offset(x(pts[i].ts), y(pts[i].aqiValue)));
    }
    for (final run in runs.where((r) => r.length > 1)) {
      final line = smoothPath(run);
      c.drawPath(
        Path.from(line)
          ..lineTo(run.last.dx, plot.bottom)
          ..lineTo(run.first.dx, plot.bottom)
          ..close(),
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [
              t.accent.withValues(alpha: .28),
              t.accent.withValues(alpha: .02),
            ],
          ).createShader(plot),
      );
      c.drawPath(
        line,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.2
          ..strokeJoin = StrokeJoin.round
          ..color = t.accent,
      );
    }
    if (hit != null) {
      final o = Offset(x(hit!.ts), y(hit!.aqiValue));
      c.drawLine(
        Offset(o.dx, plot.top),
        Offset(o.dx, plot.bottom),
        Paint()
          ..color = t.inkSoft
          ..strokeWidth = 1,
      );
      c.drawCircle(o, 5.5, Paint()..color = t.accent);
      c.drawCircle(
        o,
        5.5,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2
          ..color = t.solid,
      );
    }
  }

  @override
  bool shouldRepaint(_PastPainter o) =>
      o.pts != pts || o.hit != hit || o.t != t;
}
