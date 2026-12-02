import 'package:flutter/material.dart';
import 'package:pura_air/design/icons.dart';

import 'glass.dart';
import 'tokens.dart';

class NavItem {
  const NavItem(this.label, this.icon, this.activeIcon);
  final String label;
  final IconData icon;
  final IconData activeIcon;
}

final navItems = <NavItem>[
  NavItem('Home', PhosphorIconsRegular.houseLine, PhosphorIconsFill.houseLine),
  NavItem('Forecast', PhosphorIconsRegular.chartLine, PhosphorIconsFill.chartLine),
  NavItem('Control', PhosphorIconsRegular.fan, PhosphorIconsFill.fan),
  NavItem('Devices', PhosphorIconsRegular.squaresFour, PhosphorIconsFill.squaresFour),
];

/// Floating frosted strip holding four separate icon tiles.
class NavStrip extends StatelessWidget {
  const NavStrip({super.key, required this.index, required this.onSelect});
  final int index;
  final ValueChanged<int> onSelect;

  @override
  Widget build(BuildContext context) {
    final bottom = MediaQuery.paddingOf(context).bottom;
    return Padding(
      padding: EdgeInsets.fromLTRB(Gap.edge, 0, Gap.edge, bottom > 0 ? bottom : Gap.l),
      child: Center(
        heightFactor: 1,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 440),
          child: Glass(
            strong: true,
            floating: true,
            radius: 32,
            padding: const EdgeInsets.all(Gap.s),
            child: Row(
              children: [
                for (var i = 0; i < navItems.length; i++) ...[
                  if (i > 0) const SizedBox(width: Gap.s),
                  Expanded(
                    child: _Tile(
                      item: navItems[i],
                      active: i == index,
                      onTap: () => onSelect(i),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _Tile extends StatelessWidget {
  const _Tile({required this.item, required this.active, required this.onTap});
  final NavItem item;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final t = AirTokens.of(context);
    final color = active ? t.onPick : t.inkSoft;
    return Pressable(
      onTap: onTap,
      label: item.label,
      selected: active,
      child: AnimatedContainer(
        duration: Motion.base,
        curve: Motion.ease,
        height: 60,
        decoration: ShapeDecoration(
          color: active
              ? t.pick
              : t.ink.withValues(alpha: t.isDark ? .07 : .045),
          shape: RoundedSuperellipseBorder(
            borderRadius: BorderRadius.circular(22),
          ),
        ),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            AnimatedSwitcher(
              duration: Motion.quick,
              child: Icon(
                active ? item.activeIcon : item.icon,
                key: ValueKey(active),
                size: 23,
                color: color,
              ),
            ),
            const SizedBox(height: 3),
            Text(
              item.label,
              maxLines: 1,
              textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.2),
              style: Theme.of(context).textTheme.labelSmall!.copyWith(color: color),
            ),
          ],
        ),
      ),
    );
  }
}
