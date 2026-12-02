import 'package:flutter/material.dart';

import '../../design/icons.dart';
import '../../design/tokens.dart';

/// Symbol for a room on a tile edged with the colour of its air.
class RoomArt extends StatelessWidget {
  const RoomArt({super.key, required this.room, this.aqi, this.size = 60});
  final String room;
  final int? aqi;
  final double size;

  @override
  Widget build(BuildContext context) {
    final t = AirTokens.of(context);
    final c = aqi == null ? t.inkFaint : t.airFor(aqi!);
    final icon = switch (room) {
      'bedroom' => PhosphorIconsRegular.bed,
      'kitchen' => PhosphorIconsRegular.cookingPot,
      'living' => PhosphorIconsRegular.couch,
      'office' => PhosphorIconsRegular.desktop,
      _ => PhosphorIconsRegular.house,
    };
    return ExcludeSemantics(
      child: Container(
        width: size,
        height: size,
        decoration: ShapeDecoration(
          color: t.ink.withValues(alpha: t.isDark ? .08 : .05),
          shape: RoundedSuperellipseBorder(
            borderRadius: BorderRadius.circular(18),
            side: BorderSide(color: c.withValues(alpha: .65), width: 1.4),
          ),
        ),
        child: Icon(icon, size: size * .42, color: t.ink),
      ),
    );
  }
}
