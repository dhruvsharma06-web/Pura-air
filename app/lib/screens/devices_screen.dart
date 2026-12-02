import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/models.dart';
import '../design/glass.dart';
import '../design/icons.dart';
import '../design/tokens.dart';
import '../state/auth_providers.dart';
import '../state/providers.dart';
import '../widgets/common.dart';
import 'devices/boxes.dart';
import 'devices/device_sheets.dart';
import 'devices/room_art.dart';

class DevicesScreen extends ConsumerWidget {
  const DevicesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    const gap = SizedBox(height: Gap.m);
    final devices = ref.watch(devicesProvider);
    final demo = ref.watch(backendModeProvider) == BackendMode.demo;
    final accounts = ref.watch(authServiceProvider).requiresSignIn;
    final selected = ref.watch(selectedSnapshotProvider)?.deviceId;
    return ScreenBody(
      children: [
        devices.when(
          loading: () => const StateBox(
            title: 'Loading your devices',
            body: 'This takes a moment.',
          ),
          error: (e, _) => StateBox(
            title: 'Could not load your devices',
            body: friendly(e),
            action: 'Try again',
            onAction: () => ref.invalidate(rawDevicesProvider),
          ),
          data: (list) => list.isEmpty
              ? const StateBox(
                  title: 'No devices yet',
                  body: 'Add your Pura Air purifier to see the air in your room.',
                )
              : Column(
                  children: [
                    for (final s in list) ...[
                      _DeviceBox(s: s, selected: s.deviceId == selected),
                      gap,
                    ],
                  ],
                ),
        ),
        const AddDeviceBox(),
        gap,
        if (demo) ...[const DemoBox(), gap],
        const AlertsBox(),
        gap,
        const AppearanceBox(),
        gap,
        const EventsBox(),
        gap,
        if (accounts) const AccountBox(),
      ],
    );
  }
}

class _DeviceBox extends ConsumerWidget {
  const _DeviceBox({required this.s, required this.selected});
  final Snapshot s;
  final bool selected;

  String get _status {
    if (s.online) return 'Online';
    return s.lastSeen == null
        ? 'Offline'
        : 'Offline, last seen ${agoText(s.lastSeen!)}';
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final t = context.air;
    final aqi = s.aqi?.value;
    final sim = s.source == DataSource.simulator;
    final aqiText = aqi == null ? 'No reading yet' : 'AQI $aqi';
    return Glass(
      padding: const EdgeInsets.fromLTRB(Gap.l, Gap.m, Gap.s, Gap.m),
      child: Row(
        children: [
          Expanded(
            child: Pressable(
              label: '${s.name}. $aqiText. $_status.'
                  '${sim ? ' Simulated.' : ''}'
                  '${selected ? ' Selected.' : ' Tap to select.'}',
              selected: selected,
              onTap: () =>
                  ref.read(selectedDeviceIdProvider.notifier).select(s.deviceId),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 64),
                child: Row(
                  children: [
                    RoomArt(room: s.room, aqi: aqi),
                    const SizedBox(width: Gap.m),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(s.name, style: context.type.titleMedium),
                          const SizedBox(height: 2),
                          Row(
                            children: [
                              AqiDot(aqi, size: 10),
                              const SizedBox(width: Gap.s),
                              Flexible(
                                  child: Text(aqiText,
                                      style: context.type.bodyMedium)),
                            ],
                          ),
                          Text(_status, style: context.type.bodySmall),
                          if (sim || selected)
                            Padding(
                              padding: const EdgeInsets.only(top: Gap.xs),
                              child: Wrap(
                                spacing: Gap.m,
                                crossAxisAlignment: WrapCrossAlignment.center,
                                children: [
                                  if (sim)
                                    Text('Simulated',
                                        style: context.type.labelMedium),
                                  if (selected)
                                    Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Icon(PhosphorIconsFill.checkCircle,
                                            size: 16, color: t.accent),
                                        const SizedBox(width: Gap.xs),
                                        Flexible(
                                          child: Text('Selected',
                                              style: context.type.labelMedium!
                                                  .copyWith(color: t.accent)),
                                        ),
                                      ],
                                    ),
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
          Pressable(
            label: 'More options for ${s.name}',
            onTap: () => showManageDeviceSheet(context, s.deviceId),
            child: SizedBox(
              width: 48,
              height: 48,
              child: Icon(PhosphorIconsBold.dotsThree, color: t.ink),
            ),
          ),
        ],
      ),
    );
  }
}
