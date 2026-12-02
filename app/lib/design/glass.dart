import 'dart:math' as math;
import 'dart:ui';

import 'package:flutter/material.dart';

import 'tokens.dart';

/// Frosted panel.
///
/// Panels inside a page sit on [AirBackdrop], which is already smooth, so they
/// are drawn without a live blur: nothing can flicker while the page scrolls or
/// stretches. Panels that float above other panels ([floating]) blur for real.
class Glass extends StatelessWidget {
  const Glass({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(Gap.l),
    this.radius = 24,
    this.strong = false,
    this.tint,
    this.floating = false,
  });

  final Widget child;
  final EdgeInsetsGeometry padding;
  final double radius;
  final bool strong;

  /// Replaces the panel colour, for selected tiles.
  final Color? tint;

  final bool floating;

  @override
  Widget build(BuildContext context) {
    final t = AirTokens.of(context);
    final plain = MediaQuery.highContrastOf(context);
    final shape = RoundedSuperellipseBorder(
      borderRadius: BorderRadius.circular(radius),
    );
    var fill = plain ? t.solid : (strong ? t.glassStrong : t.glass);
    if (tint != null) fill = Color.alphaBlend(tint!, fill);

    Widget panel = DecoratedBox(
      decoration: ShapeDecoration(color: fill, shape: shape),
      child: CustomPaint(
        painter: _PanePainter(shape, t, tint != null),
        child: Padding(padding: padding, child: child),
      ),
    );
    if (floating && !plain) {
      panel = BackdropFilter(
        filter: ImageFilter.compose(
          outer: ImageFilter.blur(sigmaX: 20, sigmaY: 20),
          inner: _saturate,
        ),
        child: panel,
      );
    }
    return CustomPaint(
      painter: _ShadowPainter(shape, t.glassShadow),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: panel,
      ),
    );
  }

  static const ColorFilter _saturate = ColorFilter.matrix(<double>[
    1.28, -.22, -.06, 0, 0, //
    -.09, 1.16, -.07, 0, 0, //
    -.09, -.22, 1.31, 0, 0, //
    0, 0, 0, 1, 0,
  ]);
}

/// Soft shadow, drawn only outside the pane so nothing shows through the glass.
class _ShadowPainter extends CustomPainter {
  _ShadowPainter(this.shape, this.shadow);
  final ShapeBorder shape;
  final Color shadow;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    canvas.save();
    canvas.clipPath(
      Path()
        ..fillType = PathFillType.evenOdd
        ..addRect(rect.inflate(60))
        ..addPath(shape.getOuterPath(rect), Offset.zero),
    );
    canvas.drawPath(
      shape.getOuterPath(rect.deflate(6).shift(const Offset(0, 12))),
      Paint()
        ..color = shadow
        ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 12),
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(_ShadowPainter o) =>
      o.shadow != shadow || o.shape != shape;
}

/// Light pooling under the top edge and a fine rim that fades toward the
/// bottom-right corner.
class _PanePainter extends CustomPainter {
  _PanePainter(this.shape, this.t, this.solid);
  final ShapeBorder shape;
  final AirTokens t;

  /// Coloured tiles get only a hint of the top light.
  final bool solid;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    final top = Rect.fromLTWH(0, 0, size.width, math.min(size.height, 60));
    canvas.drawRect(
      top,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [
            Colors.white.withValues(
              alpha: solid ? .06 : (t.isDark ? .065 : .40),
            ),
            Colors.white.withValues(alpha: 0),
          ],
        ).createShader(top),
    );
    canvas.drawPath(
      shape.getOuterPath(rect.deflate(.5)),
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1
        ..shader = LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [t.glassEdge, t.glassEdgeSoft, t.glassEdgeSoft],
          stops: const [0, .6, 1],
        ).createShader(rect),
    );
  }

  @override
  bool shouldRepaint(_PanePainter old) =>
      old.t != t || old.shape != shape || old.solid != solid;
}

/// Press feedback: a small, fast scale. No ripple.
class Pressable extends StatefulWidget {
  const Pressable({
    super.key,
    required this.child,
    required this.onTap,
    this.label,
    this.selected,
  });
  final Widget child;
  final VoidCallback? onTap;
  final String? label;
  final bool? selected;

  @override
  State<Pressable> createState() => _PressableState();
}

class _PressableState extends State<Pressable> {
  bool _down = false;
  bool _focused = false;

  @override
  Widget build(BuildContext context) {
    final still = MediaQuery.disableAnimationsOf(context);
    return Semantics(
      button: true,
      label: widget.label,
      selected: widget.selected,
      excludeSemantics: widget.label != null,
      onTap: widget.onTap,
      child: FocusableActionDetector(
        enabled: widget.onTap != null,
        onShowFocusHighlight: (v) => setState(() => _focused = v),
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(
            onInvoke: (_) => widget.onTap?.call(),
          ),
        },
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onTap,
          onTapDown: (_) => setState(() => _down = true),
          onTapCancel: () => setState(() => _down = false),
          onTapUp: (_) => setState(() => _down = false),
          child: AnimatedScale(
            scale: _down && !still && widget.onTap != null ? .97 : 1,
            duration: Motion.quick,
            curve: Motion.ease,
            child: DecoratedBox(
              // Visible keyboard focus ring.
              position: DecorationPosition.foreground,
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(18),
                border: Border.all(
                  width: 2,
                  color: _focused
                      ? AirTokens.of(context).accent
                      : Colors.transparent,
                ),
              ),
              child: widget.child,
            ),
          ),
        ),
      ),
    );
  }
}
