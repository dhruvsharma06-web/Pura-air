import 'dart:async';

import 'package:flutter/material.dart';
import 'package:pura_air/design/icons.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/air_repository.dart';
import 'package:pura_air/data/demo_repository.dart';
import 'package:pura_air/data/models.dart';
import 'package:pura_air/design/tokens.dart';
import 'package:pura_air/screens/devices_screen.dart';
import 'package:pura_air/screens/devices/boxes.dart';
import 'package:pura_air/state/providers.dart';
import 'package:pura_air/widgets/common.dart';
import 'package:shared_preferences/shared_preferences.dart';

class FakeRepo extends DemoRepository {
  FakeRepo()
      : super(
            now: () => DateTime.utc(2026, 12, 2, 12),
            latency: Duration.zero,
            tickInterval: const Duration(hours: 1));

  bool failEvents = false;
  bool member = false;
  int claims = 0;
  Completer<void>? claimGate;

  @override
  Future<List<AppEvent>> events({int limit = 50}) async {
    if (failEvents) throw const ApiException('NETWORK', 'down');
    return super.events(limit: limit);
  }

  @override
  Future<Snapshot> claim({
    required String deviceId,
    required String claimCode,
    required String name,
    required String room,
  }) async {
    claims++;
    if (claimGate != null) await claimGate!.future;
    return super.claim(
        deviceId: deviceId, claimCode: claimCode, name: name, room: room);
  }

  @override
  Stream<List<Snapshot>> watchDevices() => super.watchDevices().map((l) => [
        for (final s in l)
          member
              ? Snapshot(
                  deviceId: s.deviceId,
                  name: s.name,
                  room: s.room,
                  online: s.online,
                  role: Role.member,
                  source: s.source,
                  controls: s.controls,
                  aqi: s.aqi,
                  lastSeen: s.lastSeen)
              : s
      ]);
}

Future<void> pump(WidgetTester tester, FakeRepo repo,
    {Size size = const Size(360, 800),
    double scale = 1,
    Brightness mode = Brightness.light}) async {
  SharedPreferences.setMockInitialValues({});
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(ProviderScope(
    overrides: [airRepositoryProvider.overrideWithValue(repo)],
    child: MaterialApp(
      theme: buildTheme(mode),
      builder: (c, child) => MediaQuery(
        data: MediaQuery.of(c).copyWith(textScaler: TextScaler.linear(scale)),
        child: child!,
      ),
      home: Scaffold(body: BackdropGroup(child: const DevicesScreen())),
    ),
  ));
  await tester.pump(const Duration(milliseconds: 50));
  await tester.pump(const Duration(milliseconds: 50));
}

Future<void> end(WidgetTester tester, FakeRepo repo) async {
  await tester.pumpWidget(const SizedBox());
  repo.dispose();
  await tester.pump(const Duration(seconds: 1));
}

Future<void> openAdd(WidgetTester tester) async {
  final btn = find.widgetWithText(AirButton, 'Add');
  await tester.scrollUntilVisible(btn, 200,
      scrollable: find.byType(Scrollable).first);
  await tap(tester, btn);
}

final moreBtn = find.byIcon(PhosphorIconsBold.dotsThree).first;

Future<void> tap(WidgetTester tester, Finder f) async {
  await tester.ensureVisible(f);
  await tester.pump();
  await tester.tap(f);
  await tester.pump(const Duration(milliseconds: 100));
  await tester.pump(const Duration(milliseconds: 500));
}

void main() {
  for (final size in [const Size(360, 800), const Size(412, 915)]) {
    for (final mode in Brightness.values) {
      testWidgets('renders ${size.width} ${mode.name} at 1.6x', (tester) async {
        final repo = FakeRepo();
        await pump(tester, repo, size: size, scale: 1.6, mode: mode);
        expect(find.text('Bedroom'), findsOneWidget);
        expect(find.text('Selected'), findsOneWidget);
        expect(find.text('Simulated'), findsWidgets);
        // Scroll through everything to surface any overflow.
        final list = find.byType(Scrollable).first;
        for (var i = 0; i < 40; i++) {
          await tester.drag(list, const Offset(0, -300));
          await tester.pump(const Duration(milliseconds: 20));
        }
        // The page bounces, so let it come to rest before looking around.
        for (var i = 0; i < 30; i++) {
          await tester.pump(const Duration(milliseconds: 50));
        }
        await tester.scrollUntilVisible(find.text('Recent events'), -200, scrollable: list);
        expect(find.text('Recent events'), findsOneWidget);
        expect(tester.takeException(), isNull);
        await end(tester, repo);
      });
    }
  }

  testWidgets('add sheet validates inline and keeps input', (tester) async {
    final repo = FakeRepo();
    await pump(tester, repo, scale: 1.6);
    await openAdd(tester);
    await tester.enterText(
        find.descendant(
            of: find.byKey(const ValueKey('device_id')),
            matching: find.byType(TextField)),
        'a!');
    await tap(tester, find.widgetWithText(AirButton, 'Add device'));
    await tester.pumpAndSettle();
    expect(find.textContaining('3 to 40 letters'), findsOneWidget);
    expect(find.textContaining('claim code printed'), findsOneWidget);
    expect(find.text('Enter a name.'), findsOneWidget);
    expect(repo.claims, 0);
    expect(find.text('a!'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await end(tester, repo);
  });

  testWidgets('blocks double submit and shows server error', (tester) async {
    final repo = FakeRepo()..claimGate = Completer<void>();
    await pump(tester, repo);
    await openAdd(tester);
    Finder field(String k) => find.descendant(
        of: find.byKey(ValueKey(k)), matching: find.byType(TextField));
    await tester.enterText(field('device_id'), 'PA-001'); // already claimed
    await tester.enterText(field('claim_code'), 'ABCD1234');
    await tester.enterText(field('name'), 'Study');
    final add = find.widgetWithText(AirButton, 'Add device');
    await tap(tester, add);
    await tester.tap(find.byType(AirButton).last, warnIfMissed: false);
    await tester.pump();
    expect(repo.claims, 1);
    expect(tester.widget<TextField>(field('name')).enabled, isFalse);
    repo.claimGate!.complete();
    await tester.pumpAndSettle();
    expect(find.textContaining('already claimed'), findsOneWidget);
    expect(find.text('Study'), findsOneWidget); // input kept
    expect(tester.widget<TextField>(field('name')).enabled, isTrue);
    await end(tester, repo);
  });

  testWidgets('owner sees owner actions', (tester) async {
    final repo = FakeRepo();
    await pump(tester, repo);
    await tap(tester, moreBtn);
    expect(find.text('Save changes'), findsOneWidget);
    expect(find.text('Create share code'), findsOneWidget);
    expect(find.text('People with access'), findsOneWidget);
    expect(find.text('Remove this device'), findsOneWidget);
    await tap(tester, find.text('Create share code'));
    expect(find.byKey(const ValueKey('share_code')), findsOneWidget);
    expect(find.text('Copy code'), findsOneWidget);
    await tap(tester, find.text('Remove this device'));
    expect(find.textContaining('removes everyone'), findsOneWidget);
    await end(tester, repo);
  });

  testWidgets('members only see leave', (tester) async {
    final repo = FakeRepo()..member = true;
    await pump(tester, repo);
    await tap(tester, moreBtn);
    expect(find.text('Save changes'), findsNothing);
    expect(find.text('Create share code'), findsNothing);
    expect(find.text('People with access'), findsNothing);
    await tap(tester, find.text('Leave this device'));
    expect(find.text('Leave Bedroom?'), findsOneWidget);
    expect(find.text('Leave device'), findsOneWidget);
    await end(tester, repo);
  });

  testWidgets('events error state offers retry', (tester) async {
    final repo = FakeRepo()..failEvents = true;
    await pump(tester, repo);
    await tester.scrollUntilVisible(find.text('Recent events'), 300,
        scrollable: find.byType(Scrollable).first);
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('Could not load events'), findsOneWidget);
    repo.failEvents = false;
    await tester.tap(find.text('Try again').last);
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('Could not load events'), findsNothing);
    await end(tester, repo);
  });

  testWidgets('demo event pushes AQI over 100 and confirms inline',
      (tester) async {
    final repo = FakeRepo();
    await pump(tester, repo);
    final before = repo.current.first.aqi!.value;
    final btn = find.widgetWithText(AirButton, 'Cooking');
    await tester.scrollUntilVisible(btn, 300,
        scrollable: find.byType(Scrollable).first);
    await tap(tester, btn);
    expect(find.textContaining('Cooking started in Bedroom'), findsOneWidget);
    expect(find.textContaining('Watch Home'), findsOneWidget);
    expect(repo.current.first.aqi!.value, greaterThan(100),
        reason: 'was $before');
    await end(tester, repo);
  });

  testWidgets('events show four rows, then all on request', (tester) async {
    final repo = FakeRepo();
    await pump(tester, repo);
    final list = find.byType(Scrollable).first;
    await tester.scrollUntilVisible(find.text('Show all'), 300,
        scrollable: list);
    expect(find.byType(EventsBox), findsOneWidget);
    expect(find.textContaining('above your alert level'), findsNothing);
    int rows() => find
        .descendant(
            of: find.byType(EventsBox), matching: find.byType(Icon))
        .evaluate()
        .length;
    expect(rows(), 4);
    await tap(tester, find.text('Show all'));
    expect(rows(), greaterThan(4));
    expect(rows(), lessThanOrEqualTo(8));
    await end(tester, repo);
  });

  testWidgets('account box hidden without accounts', (tester) async {
    final repo = FakeRepo();
    await pump(tester, repo);
    await tester.scrollUntilVisible(find.text('Recent events'), 300,
        scrollable: find.byType(Scrollable).first);
    expect(find.byType(AccountBox), findsNothing);
    await end(tester, repo);
  });
}
