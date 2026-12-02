import 'package:flutter/material.dart';

/// Colour, type, spacing and motion tokens. Nothing else in the app may
/// hard-code a colour, so light and dark always stay in step.
@immutable
class AirTokens extends ThemeExtension<AirTokens> {
  const AirTokens({
    required this.backdropBottom,
    required this.glass,
    required this.glassStrong,
    required this.glassEdge,
    required this.glassEdgeSoft,
    required this.glassShadow,
    required this.warm,
    required this.water,
    required this.ink,
    required this.inkSoft,
    required this.inkFaint,
    required this.accent,
    required this.onAccent,
    required this.pick,
    required this.onPick,
    required this.danger,
    required this.hairline,
    required this.solid,
    required this.air,
    required this.isDark,
  });

  final Color backdropBottom;

  /// Panel fill, sits over the blurred backdrop.
  final Color glass;

  /// Denser fill for controls and the bottom strip.
  final Color glassStrong;
  final Color glassEdge;
  final Color glassEdgeSoft;
  final Color glassShadow;

  /// Heat and water, used only for temperature and humidity.
  final Color warm;
  final Color water;
  final Color ink;
  final Color inkSoft;
  final Color inkFaint;
  final Color accent;
  final Color onAccent;

  /// Selected tiles and main buttons: solid ink, like a physical key.
  final Color pick;
  final Color onPick;
  final Color danger;
  final Color hairline;

  /// Opaque panel used when the user asks for high contrast.
  final Color solid;

  /// Good, Satisfactory, Moderate, Poor, Very Poor, Severe.
  final List<Color> air;
  final bool isDark;

  static const light = AirTokens(
    backdropBottom: Color(0xFFCCD3D6),
    glass: Color(0x99FFFFFF),
    glassStrong: Color(0xB8FFFFFF),
    glassEdge: Color(0xE6FFFFFF),
    glassEdgeSoft: Color(0x40FFFFFF),
    glassShadow: Color(0x22303A40),
    warm: Color(0xFFC9461A),
    water: Color(0xFF1583E0),
    ink: Color(0xFF1F2528),
    inkSoft: Color(0xFF353D41),
    inkFaint: Color(0xFF454E52),
    accent: Color(0xFF0B6F73),
    onAccent: Color(0xFFFFFFFF),
    pick: Color(0xFF1B2023),
    onPick: Color(0xFFFFFFFF),
    danger: Color(0xFFA23B36),
    hairline: Color(0x1F1F2528),
    solid: Color(0xFFF3F5F6),
    air: [
      Color(0xFF17936A),
      Color(0xFF7C9A22),
      Color(0xFFD18A12),
      Color(0xFFD96A24),
      Color(0xFFC83A3F),
      Color(0xFF8A2450),
    ],
    isDark: false,
  );

  static const dark = AirTokens(
    backdropBottom: Color(0xFF17191A),
    glass: Color(0x66363C40),
    glassStrong: Color(0xB0282E32),
    glassEdge: Color(0x4DFFFFFF),
    glassEdgeSoft: Color(0x14FFFFFF),
    glassShadow: Color(0x66000000),
    warm: Color(0xFFFF8A5B),
    water: Color(0xFF4FB2FF),
    ink: Color(0xFFF0F2F3),
    inkSoft: Color(0xFFC3C9CC),
    inkFaint: Color(0xFFBCC2C5),
    accent: Color(0xFF62C9CB),
    onAccent: Color(0xFF06231F),
    pick: Color(0xFFF0F3F4),
    onPick: Color(0xFF14181A),
    danger: Color(0xFFF0958E),
    hairline: Color(0x24FFFFFF),
    solid: Color(0xFF2A2E30),
    air: [
      Color(0xFF3FC79A),
      Color(0xFFA9C64B),
      Color(0xFFF0B544),
      Color(0xFFF58D4C),
      Color(0xFFF06468),
      Color(0xFFD7679B),
    ],
    isDark: true,
  );

  static AirTokens of(BuildContext context) =>
      Theme.of(context).extension<AirTokens>()!;

  Color airFor(int aqi) {
    if (aqi <= 50) return air[0];
    if (aqi <= 100) return air[1];
    if (aqi <= 200) return air[2];
    if (aqi <= 300) return air[3];
    if (aqi <= 400) return air[4];
    return air[5];
  }

  /// The two palettes are fixed sets, never tweaked per field, so there is
  /// nothing to override; required by [ThemeExtension].
  @override
  AirTokens copyWith() => this;

  @override
  AirTokens lerp(covariant AirTokens? other, double t) {
    if (other == null) return this;
    Color c(Color a, Color b) => Color.lerp(a, b, t)!;
    return AirTokens(
      backdropBottom: c(backdropBottom, other.backdropBottom),
      glass: c(glass, other.glass),
      glassStrong: c(glassStrong, other.glassStrong),
      glassEdge: c(glassEdge, other.glassEdge),
      glassEdgeSoft: c(glassEdgeSoft, other.glassEdgeSoft),
      glassShadow: c(glassShadow, other.glassShadow),
      warm: c(warm, other.warm),
      water: c(water, other.water),
      ink: c(ink, other.ink),
      inkSoft: c(inkSoft, other.inkSoft),
      inkFaint: c(inkFaint, other.inkFaint),
      accent: c(accent, other.accent),
      onAccent: c(onAccent, other.onAccent),
      pick: c(pick, other.pick),
      onPick: c(onPick, other.onPick),
      danger: c(danger, other.danger),
      hairline: c(hairline, other.hairline),
      solid: c(solid, other.solid),
      air: [for (var i = 0; i < air.length; i++) c(air[i], other.air[i])],
      isDark: t < .5 ? isDark : other.isDark,
    );
  }
}

abstract final class Gap {
  static const xs = 4.0, s = 8.0, m = 12.0, l = 16.0, xl = 24.0;

  /// Screen side margin.
  static const edge = 16.0;

  /// Room below the last box so the floating strip never covers it.
  static const strip = 116.0;
}

abstract final class Motion {
  static const quick = Duration(milliseconds: 160);
  static const base = Duration(milliseconds: 240);
  static const ease = Curves.easeOutCubic;
}

ThemeData buildTheme(Brightness brightness) {
  final t = brightness == Brightness.dark ? AirTokens.dark : AirTokens.light;
  const family = 'InstrumentSans';
  TextStyle s(
    double size,
    double w,
    double height, {
    double track = 0,
    Color? color,
  }) => TextStyle(
    fontFamily: family,
    fontSize: size,
    height: height,
    letterSpacing: track,
    color: color ?? t.ink,
    fontVariations: [FontVariation('wght', w)],
  );

  return ThemeData(
    useMaterial3: true,
    brightness: brightness,
    fontFamily: family,
    scaffoldBackgroundColor: t.backdropBottom,
    colorScheme: ColorScheme.fromSeed(
      seedColor: t.accent,
      brightness: brightness,
      primary: t.accent,
      onPrimary: t.onAccent,
      surface: t.solid,
      onSurface: t.ink,
      error: t.danger,
    ),
    splashFactory: NoSplash.splashFactory,
    highlightColor: Colors.transparent,
    textTheme: TextTheme(
      displayLarge: s(86, 430, 1, track: -4),
      displayMedium: s(44, 560, 1, track: -1.2),
      headlineMedium: s(28, 520, 1.15, track: -.8),
      titleLarge: s(19, 580, 1.25, track: -.25),
      titleMedium: s(16, 580, 1.25, track: -.1),
      bodyLarge: s(17, 450, 1.4),
      bodyMedium: s(15, 450, 1.4, color: t.inkSoft),
      bodySmall: s(13, 500, 1.35, color: t.inkFaint),
      labelLarge: s(15, 600, 1.2),
      labelMedium: s(13, 540, 1.2, color: t.inkSoft),
      labelSmall: s(11.5, 540, 1.2, color: t.inkSoft),
    ),
    extensions: [t],
  );
}
