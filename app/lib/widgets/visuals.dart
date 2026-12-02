import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../design/glass.dart';
import '../design/tokens.dart';

/// Small drawings that show a value, not just decorate it.

/// One reading in one box. Every metric uses the same layout.
class MetricBox extends StatelessWidget {
  const MetricBox({
    super.key,
    required this.name,
    required this.value,
    required this.unit,
    required this.color,
    required this.points,
    this.note,
    this.onTap,
  });
  final String name;

  /// Null when the device has no such sensor.
  final String? value;
  final String unit;
  final String? note;
  final Color color;
  final List<double> points;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final type = Theme.of(context).textTheme;
    final box = Glass(
      padding: const EdgeInsets.fromLTRB(Gap.l, 14, Gap.l, 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          MetricValue(name, value, unit),
          const SizedBox(height: Gap.s),
          SizedBox(
            height: 38,
            width: double.infinity,
            child: points.length > 1
                ? ExcludeSemantics(
                    child: Sparkline(points: points, color: color))
                : null,
          ),
          if (note != null) ...[
            const SizedBox(height: Gap.s),
            Row(
              children: [
                Container(
                  width: 6,
                  height: 6,
                  decoration:
                      BoxDecoration(color: color, shape: BoxShape.circle),
                ),
                const SizedBox(width: Gap.s),
                Flexible(child: Text(note!, style: type.bodySmall)),
              ],
            ),
          ],
        ],
      ),
    );
    if (onTap == null) return box;
    return Pressable(
      onTap: onTap,
      label: '$name ${value ?? 'no sensor'} $unit. ${note ?? ''}. Open forecast',
      child: box,
    );
  }
}

class MetricValue extends StatelessWidget {
  const MetricValue(this.name, this.value, this.unit, {super.key});
  final String name;
  final String? value;
  final String unit;

  @override
  Widget build(BuildContext context) {
    final type = Theme.of(context).textTheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(name, style: type.labelMedium),
        const SizedBox(height: 2),
        if (value == null)
          Text('No sensor', style: type.bodyMedium)
        else
          Text.rich(
            TextSpan(children: [
              TextSpan(text: value, style: type.headlineMedium),
              TextSpan(text: ' $unit', style: type.bodySmall),
            ]),
          ),
      ],
    );
  }
}

/// How much of PM10 is fine dust (PM2.5) and how much is coarse.
class SizeMix extends StatelessWidget {
  const SizeMix({super.key, required this.pm25, required this.pm10});
  final double pm25, pm10;

  @override
  Widget build(BuildContext context) {
    final t = AirTokens.of(context);
    final type = Theme.of(context).textTheme;
    final fine = pm10 <= 0 ? 0.0 : (pm25 / pm10).clamp(0.0, 1.0);
    return Semantics(
      label: '${(fine * 100).round()} percent fine, '
          '${((1 - fine) * 100).round()} percent coarse',
      excludeSemantics: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _Grow(
            value: fine,
            builder: (v) => SizedBox(
              height: 6,
              child: CustomPaint(painter: _MixPainter(v, t)),
            ),
          ),
          const SizedBox(height: Gap.s),
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            spacing: Gap.m,
            children: [
              Text('Fine ${(fine * 100).round()}%', style: type.bodySmall),
              Text('Coarse ${((1 - fine) * 100).round()}%',
                  style: type.bodySmall),
            ],
          ),
        ],
      ),
    );
  }
}

class _MixPainter extends CustomPainter {
  _MixPainter(this.v, this.t);
  final double v;
  final AirTokens t;

  @override
  void paint(Canvas c, Size s) {
    final r = Radius.circular(s.height / 2);
    c.clipRRect(RRect.fromRectAndRadius(Offset.zero & s, r));
    final x = v * s.width;
    c.drawRect(Rect.fromLTRB(0, 0, x - 1, s.height), Paint()..color = t.ink);
    c.drawRect(Rect.fromLTRB(x + 1, 0, s.width, s.height),
        Paint()..color = t.ink.withValues(alpha: t.isDark ? .30 : .22));
  }

  @override
  bool shouldRepaint(_MixPainter o) => o.v != v || o.t != t;
}

class Sparkline extends StatelessWidget {
  const Sparkline({super.key, required this.points, required this.color});
  final List<double> points;
  final Color color;

  @override
  Widget build(BuildContext context) =>
      CustomPaint(size: Size.infinite, painter: _SparkPainter(points, color));
}

class _SparkPainter extends CustomPainter {
  _SparkPainter(this.p, this.color);
  final List<double> p;
  final Color color;

  @override
  void paint(Canvas c, Size s) {
    if (p.length < 2) return;
    final lo = p.reduce(math.min), hi = p.reduce(math.max);
    final span = math.max(hi - lo, 6), mid = (hi + lo) / 2;
    Offset at(int i) => Offset(
          i / (p.length - 1) * (s.width - 6),
          s.height * .5 - (p[i] - mid) / span * (s.height - 12),
        );
    final line = smoothPath([for (var i = 0; i < p.length; i++) at(i)]);
    final end = at(p.length - 1);
    final fill = Path.from(line)
      ..lineTo(end.dx, s.height)
      ..lineTo(0, s.height)
      ..close();
    c.drawPath(
      fill,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [color.withValues(alpha: .20), color.withValues(alpha: 0)],
        ).createShader(Offset.zero & s),
    );
    // Older readings fade back.
    c.drawPath(
      line,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.8
        ..strokeJoin = StrokeJoin.round
        ..strokeCap = StrokeCap.round
        ..shader = LinearGradient(
          colors: [color.withValues(alpha: .35), color],
        ).createShader(Offset.zero & s),
    );
    c.drawCircle(end, 3.2, Paint()..color = color);
  }

  @override
  bool shouldRepaint(_SparkPainter o) => o.p != p || o.color != color;
}

/// Monotone cubic, so a chart never overshoots the data it shows.
Path smoothPath(List<Offset> p) {
  final path = Path()..moveTo(p.first.dx, p.first.dy);
  if (p.length < 3) {
    for (final o in p.skip(1)) {
      path.lineTo(o.dx, o.dy);
    }
    return path;
  }
  final n = p.length;
  final d = List<double>.filled(n - 1, 0), m = List<double>.filled(n, 0);
  for (var i = 0; i < n - 1; i++) {
    final dx = p[i + 1].dx - p[i].dx;
    d[i] = dx == 0 ? 0 : (p[i + 1].dy - p[i].dy) / dx;
  }
  m[0] = d[0];
  m[n - 1] = d[n - 2];
  for (var i = 1; i < n - 1; i++) {
    m[i] = d[i - 1] * d[i] <= 0 ? 0 : 2 * d[i - 1] * d[i] / (d[i - 1] + d[i]);
  }
  for (var i = 0; i < n - 1; i++) {
    final h = (p[i + 1].dx - p[i].dx) / 3;
    path.cubicTo(p[i].dx + h, p[i].dy + m[i] * h, p[i + 1].dx - h,
        p[i + 1].dy - m[i + 1] * h, p[i + 1].dx, p[i + 1].dy);
  }
  return path;
}

class _Grow extends StatelessWidget {
  const _Grow({required this.value, required this.builder});
  final double value;
  final Widget Function(double) builder;

  @override
  Widget build(BuildContext context) => TweenAnimationBuilder<double>(
        tween: Tween(end: value),
        duration: MediaQuery.disableAnimationsOf(context)
            ? Duration.zero
            : const Duration(milliseconds: 420),
        curve: Motion.ease,
        builder: (_, v, _) => builder(v),
      );
}
