import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../data/models.dart';
import '../design/icons.dart';
import '../design/tokens.dart';

/// What is likely changing the air: a plain symbol inside a ring that shows
/// how sure the model is.
class CauseArt extends StatelessWidget {
  const CauseArt({
    super.key,
    required this.label,
    this.confidence = 0,
    this.uncertain = false,
    this.size = 84,
  });
  final CauseLabel label;
  final double confidence;
  final bool uncertain;
  final double size;

  @override
  Widget build(BuildContext context) {
    final t = AirTokens.of(context);
    final known = !uncertain && label != CauseLabel.unknown;
    final color = causeColor(t, known ? label : CauseLabel.unknown);
    final icon = !known
        ? PhosphorIconsRegular.question
        : switch (label) {
            CauseLabel.normal => PhosphorIconsBold.check,
            CauseLabel.cooking => PhosphorIconsRegular.cookingPot,
            CauseLabel.smoke => PhosphorIconsRegular.flame,
            CauseLabel.dust => PhosphorIconsRegular.broom,
            CauseLabel.outdoor => PhosphorIconsRegular.wind,
            CauseLabel.unknown => PhosphorIconsRegular.question,
          };
    return ExcludeSemantics(
      child: TweenAnimationBuilder<double>(
        tween: Tween(end: known ? confidence.clamp(0.0, 1.0) : 0),
        duration: MediaQuery.disableAnimationsOf(context)
            ? Duration.zero
            : const Duration(milliseconds: 500),
        curve: Motion.ease,
        builder: (_, v, child) => CustomPaint(
          painter: _SureRing(v, color, t),
          child: child,
        ),
        child: SizedBox.square(
          dimension: size,
          child: Icon(icon, size: size * .38, color: t.ink),
        ),
      ),
    );
  }
}

Color causeColor(AirTokens t, CauseLabel label) => switch (label) {
      CauseLabel.normal => t.accent,
      CauseLabel.cooking => t.warm,
      CauseLabel.smoke => t.air[4],
      CauseLabel.dust => t.air[2],
      CauseLabel.outdoor => t.water,
      CauseLabel.unknown => t.inkFaint,
    };

class _SureRing extends CustomPainter {
  _SureRing(this.v, this.color, this.t);
  final double v;
  final Color color;
  final AirTokens t;

  @override
  void paint(Canvas c, Size s) {
    final o = s.center(Offset.zero);
    final r = s.width / 2 - 4;
    final line = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.6
      ..strokeCap = StrokeCap.round;
    c.drawCircle(o, r, line..color = t.ink.withValues(alpha: t.isDark ? .14 : .09));
    if (v > 0) {
      c.drawArc(Rect.fromCircle(center: o, radius: r), -math.pi / 2,
          v * 2 * math.pi, false, line..color = color);
    }
  }

  @override
  bool shouldRepaint(_SureRing o) => o.v != v || o.color != color || o.t != t;
}
