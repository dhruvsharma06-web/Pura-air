import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import 'tokens.dart';

/// A clock for ambient motion, capped at [fps] and silent when motion is off.
class _Clock extends ValueNotifier<double> {
  _Clock(TickerProvider vsync, {required this.fps}) : super(0) {
    _ticker = vsync.createTicker((d) {
      final t = d.inMicroseconds / 1e6;
      if (t - value >= 1 / (fps + 1)) value = t;
    })
      ..start();
  }
  final int fps;
  late final Ticker _ticker;

  set muted(bool v) => _ticker.muted = v;

  @override
  void dispose() {
    _ticker.dispose();
    super.dispose();
  }
}

/// Studio backdrop. Neutral greys with a single light that takes the colour of
/// the air. Smooth by design, so panels on top need no live blur.
class AirBackdrop extends StatelessWidget {
  const AirBackdrop({super.key, required this.aqi});

  /// Null when there is no reading.
  final int? aqi;

  @override
  Widget build(BuildContext context) {
    final t = AirTokens.of(context);
    return ExcludeSemantics(
      child: TweenAnimationBuilder<Color?>(
        tween: ColorTween(end: aqi == null ? t.inkFaint : t.airFor(aqi!)),
        duration: const Duration(milliseconds: 900),
        builder: (_, air, _) => RepaintBoundary(
          child: CustomPaint(
            size: Size.infinite,
            painter: _LightPainter(t, air ?? t.accent),
          ),
        ),
      ),
    );
  }
}

class _LightPainter extends CustomPainter {
  _LightPainter(this.t, this.air);
  final AirTokens t;
  final Color air;

  @override
  void paint(Canvas c, Size s) {
    final all = Offset.zero & s;
    c.drawRect(
      all,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: t.isDark
              ? const [Color(0xFF191C1E), Color(0xFF131517), Color(0xFF0C0D0E)]
              : const [Color(0xFFF1F3F4), Color(0xFFE4E8EA), Color(0xFFD3D9DC)],
          stops: const [0, .46, 1],
        ).createShader(all),
    );
    void light(double x, double y, double r, Color col, double a) {
      final o = Offset(s.width * x, s.height * y);
      final rad = s.shortestSide * r;
      c.drawCircle(
        o,
        rad,
        Paint()
          ..shader = ui.Gradient.radial(o, rad, [
            col.withValues(alpha: a),
            col.withValues(alpha: a * .42),
            col.withValues(alpha: 0),
          ], const [0, .45, 1]),
      );
    }

    final d = t.isDark;
    // The key light, behind the device.
    light(.5, .26, .95, air, d ? .34 : .36);
    // Bounce from the floor, so lower panels have depth too.
    light(.12, .86, .90, air, d ? .16 : .18);
    light(1.0, .98, .85, d ? const Color(0xFF8FA3AD) : Colors.white, d ? .10 : .7);
  }

  @override
  bool shouldRepaint(_LightPainter o) => o.t != t || o.air != air;
}

/// Position of an AQI on the scale, 0 to 1. Each of the six official bands
/// gets an equal share, so the common range is readable.
double scaleOf(int aqi) {
  const edges = [0, 50, 100, 200, 300, 400, 500];
  for (var i = 0; i < 6; i++) {
    if (aqi <= edges[i + 1]) {
      return (i + (aqi - edges[i]) / (edges[i + 1] - edges[i])) / 6;
    }
  }
  return 1;
}

/// The purifier under its AQI arc, with the reading in between. Part of the
/// page: it scrolls away with it.
class DeviceStage extends StatefulWidget {
  const DeviceStage({
    super.key,
    required this.aqi,
    required this.fan,
    required this.mist,
    required this.online,
    required this.child,
  });

  final int? aqi;
  final bool fan;
  final bool mist;
  final bool online;

  /// The reading, placed inside the arc.
  final Widget child;

  static const boardWidth = 390.0;
  static const boardHeight = 474.0;

  static double scaleFor(double width) => math.min(width, 470) / boardWidth;
  static double heightFor(double width) => boardHeight * scaleFor(width);

  @override
  State<DeviceStage> createState() => _DeviceStageState();
}

/// Where the render sits on the board, and where its screen is inside it.
const _device = Rect.fromLTWH(45, 178, 300, 300 / 1.0292);
const _screenQuad = [
  Offset(.4107, .6661),
  Offset(.5798, .6964),
  Offset(.5788, .8284),
  Offset(.4118, .7945),
];
const _hub = Offset(195, 216);
const _arcR = 166.0;

class _DeviceStageState extends State<DeviceStage>
    with SingleTickerProviderStateMixin {
  late final _clock = _Clock(this, fps: 30);
  static bool _precached = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
    if (!_precached) {
      _precached = true;
      for (final n in const ['light', 'dark', 'led']) {
        precacheImage(AssetImage('assets/device/$n.webp'), context);
      }
    }
  }

  @override
  void didUpdateWidget(DeviceStage old) {
    super.didUpdateWidget(old);
    _sync();
  }

  /// Runs only while there is something to move.
  void _sync() => _clock.muted = MediaQuery.disableAnimationsOf(context) ||
      !widget.online ||
      !(widget.fan || widget.mist);

  @override
  void dispose() {
    _clock.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = AirTokens.of(context);
    final lit = widget.online ? widget.aqi : null;
    final air = lit == null ? t.inkFaint : t.airFor(lit);
    final still = MediaQuery.disableAnimationsOf(context);
    return LayoutBuilder(
      builder: (context, box) {
        final k = DeviceStage.scaleFor(box.maxWidth);
        final left = (box.maxWidth - DeviceStage.boardWidth * k) / 2;
        Rect place(Rect r) => Rect.fromLTWH(
            left + r.left * k, r.top * k, r.width * k, r.height * k);
        final dev = place(_device);
        return Stack(
          clipBehavior: Clip.none,
          children: [
            Positioned.fill(
              child: ExcludeSemantics(
                child: RepaintBoundary(
                  child: TweenAnimationBuilder<double>(
                    tween: Tween(begin: 0, end: lit == null ? 0 : scaleOf(lit)),
                    duration: still
                        ? Duration.zero
                        : const Duration(milliseconds: 1100),
                    curve: Curves.easeOutQuart,
                    builder: (_, v, _) =>
                        CustomPaint(painter: _ArcPainter(t, v, lit)),
                  ),
                ),
              ),
            ),
            // Light on the floor, in the colour of the air.
            Positioned.fromRect(
              rect: dev,
              child: ExcludeSemantics(
                child: Image.asset(
                  'assets/device/led.webp',
                  fit: BoxFit.fill,
                  color: air.withValues(
                      alpha: lit == null ? 0 : (t.isDark ? .95 : .75)),
                  colorBlendMode: BlendMode.srcIn,
                  gaplessPlayback: true,
                  errorBuilder: (_, _, _) => const SizedBox.shrink(),
                ),
              ),
            ),
            Positioned.fromRect(
              rect: dev,
              child: ExcludeSemantics(
                child: AnimatedSwitcher(
                  duration: Motion.base,
                  child: Image.asset(
                    t.isDark
                        ? 'assets/device/dark.webp'
                        : 'assets/device/light.webp',
                    key: ValueKey(t.isDark),
                    fit: BoxFit.fill,
                    width: dev.width,
                    height: dev.height,
                    filterQuality: FilterQuality.medium,
                    gaplessPlayback: true,
                    errorBuilder: (_, _, _) => const SizedBox.shrink(),
                  ),
                ),
              ),
            ),
            if (lit != null)
              Positioned.fromRect(
                rect: dev,
                child: ExcludeSemantics(
                  child: CustomPaint(
                    painter: _ScreenPainter(
                      lit,
                      AirTokens.dark.airFor(lit),
                      widget.fan,
                      widget.mist,
                    ),
                  ),
                ),
              ),
            if (widget.online && (widget.fan || widget.mist) && !still)
              Positioned.fill(
                child: IgnorePointer(
                  child: ExcludeSemantics(
                    child: RepaintBoundary(
                      child: CustomPaint(
                        painter:
                            _AirflowPainter(_clock, t, widget.fan, widget.mist),
                      ),
                    ),
                  ),
                ),
              ),
            Positioned(
              left: 0,
              right: 0,
              top: 76 * k,
              child: widget.child,
            ),
          ],
        );
      },
    );
  }
}

void _fit(Canvas c, Size s) {
  final k = DeviceStage.scaleFor(s.width);
  c.translate((s.width - DeviceStage.boardWidth * k) / 2, 0);
  c.scale(k);
}

/// A thin instrument arc over the device. Six official bands, hairline ticks.
class _ArcPainter extends CustomPainter {
  _ArcPainter(this.t, this.value, this.aqi);
  final AirTokens t;
  final double value;
  final int? aqi;

  static const start = math.pi * .97;
  static const sweep = math.pi * 1.06;

  @override
  void paint(Canvas c, Size s) {
    c.save();
    _fit(c, s);
    final ring = Rect.fromCircle(center: _hub, radius: _arcR);
    const gap = .012;
    const seg = sweep / 6;
    final line = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3
      ..strokeCap = StrokeCap.butt;
    for (var i = 0; i < 6; i++) {
      final a0 = start + i * seg + gap, len = seg - gap * 2;
      c.drawArc(ring, a0, len, false,
          line..color = t.ink.withValues(alpha: t.isDark ? .16 : .13));
    }
    for (var i = 0; i <= 60; i++) {
      final a = start + sweep * i / 60;
      final d = Offset(math.cos(a), math.sin(a));
      final long = i % 10 == 0;
      c.drawLine(
        _hub + d * (_arcR - 8),
        _hub + d * (_arcR - (long ? 15 : 11.5)),
        Paint()
          ..strokeWidth = long ? 1.2 : .8
          ..color = t.ink.withValues(alpha: long ? .42 : .20),
      );
    }
    if (aqi != null) {
      final col = t.airFor(aqi!);
      final end = sweep * value;
      c.drawArc(
        ring,
        start,
        end,
        false,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 8
          ..color = col.withValues(alpha: .32)
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 7),
      );
      for (var i = 0; i < 6; i++) {
        final len = (value * 6 - i).clamp(0.0, 1.0) * (seg - gap * 2);
        if (len > .004) {
          c.drawArc(ring, start + i * seg + gap, len, false,
              line
                ..strokeWidth = 4
                ..color = col);
        }
      }
      final a = start + end;
      final d = Offset(math.cos(a), math.sin(a));
      c.drawLine(
        _hub + d * (_arcR - 11),
        _hub + d * (_arcR + 11),
        Paint()
          ..strokeWidth = 3.2
          ..strokeCap = StrokeCap.round
          ..color = t.ink,
      );
    }
    c.restore();
  }

  @override
  bool shouldRepaint(_ArcPainter o) =>
      o.t != t || o.value != value || o.aqi != aqi;
}

/// Draws the live reading onto the rendered screen, in its perspective.
class _ScreenPainter extends CustomPainter {
  _ScreenPainter(this.aqi, this.color, this.fan, this.mist);
  final int aqi;
  final Color color;
  final bool fan;
  final bool mist;

  static const _w = 98.0, _h = 70.0;

  @override
  void paint(Canvas c, Size s) {
    c.save();
    c.transform(_toQuad([
      for (final p in _screenQuad) Offset(p.dx * s.width, p.dy * s.height),
    ]));
    final text = TextPainter(
      text: TextSpan(
        text: '$aqi',
        style: const TextStyle(
          fontFamily: 'InstrumentSans',
          fontSize: 34,
          height: 1,
          letterSpacing: -1,
          color: Color(0xFFF1F4F4),
          fontVariations: [FontVariation('wght', 500)],
        ),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
    text.paint(c, const Offset(10, 9));
    text.dispose();
    c.drawRRect(
      RRect.fromRectAndRadius(
          const Rect.fromLTWH(10, 54, 78, 4), const Radius.circular(2)),
      Paint()..color = const Color(0x33FFFFFF),
    );
    c.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromLTWH(10, 54, math.max(6, 78 * scaleOf(aqi)), 4),
        const Radius.circular(2),
      ),
      Paint()..color = color,
    );
    c.restore();
  }

  /// Projective map from the flat screen to its four corners in the render
  /// (top-left, top-right, bottom-right, bottom-left).
  static Float64List _toQuad(List<Offset> q) {
    final x0 = q[0].dx, y0 = q[0].dy, x1 = q[1].dx, y1 = q[1].dy;
    final x2 = q[2].dx, y2 = q[2].dy, x3 = q[3].dx, y3 = q[3].dy;
    final dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3;
    final dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
    final den = dx1 * dy2 - dx2 * dy1;
    final g = (dx3 * dy2 - dx2 * dy3) / den;
    final h = (dx1 * dy3 - dx3 * dy1) / den;
    final m = Matrix4(
      x1 - x0 + g * x1, y1 - y0 + g * y1, 0, g, //
      x3 - x0 + h * x3, y3 - y0 + h * y3, 0, h, //
      0, 0, 1, 0, //
      x0, y0, 0, 1,
    );
    m.scaleByDouble(1 / _w, 1 / _h, 1, 1);
    return m.storage;
  }

  @override
  bool shouldRepaint(_ScreenPainter o) =>
      o.aqi != aqi || o.color != color || o.fan != fan || o.mist != mist;
}

/// Clean air rising from the plants, as soft out-of-focus streaks, and mist.
class _AirflowPainter extends CustomPainter {
  _AirflowPainter(this.clock, this.t, this.fan, this.mist)
      : super(repaint: clock);
  final ValueNotifier<double> clock;
  final AirTokens t;
  final bool fan;
  final bool mist;

  static final Paint _fill = Paint();

  @override
  void paint(Canvas c, Size s) {
    c.save();
    _fit(c, s);
    final k = clock.value;
    if (fan) {
      for (var i = 0; i < 11; i++) {
        final u = (i - 5) / 5;
        final p = (k * .22 + i * .381) % 1;
        final x = 195 + u * 112 + math.sin(k * .5 + i) * 5;
        final top = 262 - u.abs() * 8 - p * 74;
        final r = Rect.fromLTWH(x - 1, top, 2, 40);
        final a = math.sin(p * math.pi) * (t.isDark ? .34 : .55);
        _fill.shader = ui.Gradient.linear(r.topCenter, r.bottomCenter, [
          Colors.white.withValues(alpha: 0),
          Colors.white.withValues(alpha: a),
          Colors.white.withValues(alpha: 0),
        ], const [0, .4, 1]);
        c.drawRRect(
            RRect.fromRectAndRadius(r, const Radius.circular(1)), _fill);
      }
    }
    if (mist) {
      for (var i = 0; i < 7; i++) {
        final p = (k * .13 + i / 7) % 1;
        final o = Offset(
            195 + math.sin(i * 2.1 + p * 2.4) * 40 * p, 246 - 76 * p);
        final r = 16 + 34 * p;
        _fill.shader = ui.Gradient.radial(o, r, [
          Colors.white.withValues(alpha: (1 - p) * (t.isDark ? .16 : .40)),
          Colors.white.withValues(alpha: 0),
        ]);
        c.drawCircle(o, r, _fill);
      }
    }
    _fill.shader = null;
    c.restore();
  }

  @override
  bool shouldRepaint(_AirflowPainter o) =>
      o.t != t || o.fan != fan || o.mist != mist;
}
