import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/demo_repository.dart';
import 'package:pura_air/design/air_stage.dart';
import 'package:pura_air/design/glass.dart';
import 'package:pura_air/main.dart';
import 'package:pura_air/state/providers.dart';
import 'package:shared_preferences/shared_preferences.dart';

late DemoRepository _repo;

Future<void> open(WidgetTester tester, Size size, double scale, Brightness b, {String? device}) async {
  SharedPreferences.setMockInitialValues({'selected_device_id': ?device});
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  tester.platformDispatcher.textScaleFactorTestValue = scale;
  tester.platformDispatcher.platformBrightnessTestValue = b;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearAllTestValues);
  final repo = _repo = DemoRepository(latency: Duration.zero, tickInterval: const Duration(hours: 1));
  await tester.pumpWidget(ProviderScope(
    overrides: [airRepositoryProvider.overrideWithValue(repo)],
    child: const PuraAirApp(),
  ));
  for (var i = 0; i < 12; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> close(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  _repo.dispose();
  await tester.pump(const Duration(seconds: 40));
}

void main() {
  for (final b in Brightness.values) {
    for (final (size, scale) in const [
      (Size(360, 720), 1.0),
      (Size(360, 720), 1.6),
      (Size(412, 915), 1.3),
      (Size(800, 1200), 1.0),
    ]) {
      testWidgets('every screen fits ${size.width.round()} at ${scale}x ${b.name}', (tester) async {
        await open(tester, size, scale, b, device: 'PA-004');
        for (final tab in ['Forecast', 'Control', 'Devices', 'Home']) {
          await tester.tap(find.bySemanticsLabel(tab).last);
          for (var i = 0; i < 6; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }
          await tester.drag(find.byType(Scrollable).first, const Offset(0, -500));
          await tester.pump(const Duration(milliseconds: 100));
          expect(tester.takeException(), isNull);
        }
        await close(tester);
      });
    }
  }

  testWidgets('the purifier scrolls with the page, never behind panels', (tester) async {
    await open(tester, const Size(400, 880), 1, Brightness.dark);
    final stage = find.byType(DeviceStage);
    final before = tester.getTopLeft(stage).dy;
    await tester.drag(find.byType(Scrollable).first, const Offset(0, -200));
    await tester.pump();
    expect(tester.getTopLeft(stage).dy, lessThan(before - 150));
    // Panels inside the page must not use live blur.
    expect(
      find.descendant(
          of: find.byType(ListView), matching: find.byType(BackdropFilter)),
      findsNothing,
    );
    expect(find.byType(Glass), findsWidgets);
    await close(tester);
  });
}
