import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/auth_service.dart';
import 'package:pura_air/data/demo_repository.dart';
import 'package:pura_air/design/tokens.dart';
import 'package:pura_air/screens/auth/sign_in_screen.dart';
import 'package:pura_air/screens/devices/boxes.dart';
import 'package:pura_air/state/auth_providers.dart';
import 'package:pura_air/state/providers.dart';
import 'package:pura_air/widgets/common.dart';
import 'package:shared_preferences/shared_preferences.dart';

class FakeAuth implements AuthService {
  final _c = StreamController<AuthUser?>.broadcast();
  AuthUser? _u;
  int calls = 0;
  Completer<void>? gate;
  AuthException? fail;
  String? resetFor;

  @override
  bool get requiresSignIn => true;
  @override
  AuthUser? get current => _u;
  @override
  Stream<AuthUser?> get user => _c.stream;

  Future<void> _go(String email) async {
    calls++;
    if (gate != null) await gate!.future;
    if (fail != null) throw fail!;
    _u = AuthUser(uid: 'u1', email: email);
    _c.add(_u);
  }

  @override
  Future<void> signInEmail(String e, String p) => _go(e);
  @override
  Future<void> registerEmail(String e, String p) => _go(e);
  @override
  Future<void> sendReset(String e) async => resetFor = e;
  @override
  Future<void> signInGoogle() => _go('g@example.com');
  @override
  Future<void> signOut() async {
    _u = null;
    _c.add(null);
  }
}

Future<void> pumpApp(WidgetTester tester, Widget home, FakeAuth auth,
    {Size size = const Size(360, 800),
    double scale = 1,
    Brightness mode = Brightness.light}) async {
  SharedPreferences.setMockInitialValues({});
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(ProviderScope(
    overrides: [
      authServiceProvider.overrideWithValue(auth),
      airRepositoryProvider.overrideWithValue(DemoRepository(
          now: () => DateTime.utc(2026, 12, 2, 12),
          latency: Duration.zero,
          tickInterval: const Duration(hours: 1))),
    ],
    child: MaterialApp(
      theme: buildTheme(mode),
      builder: (c, child) => MediaQuery(
        data: MediaQuery.of(c).copyWith(textScaler: TextScaler.linear(scale)),
        child: child!,
      ),
      home: home,
    ),
  ));
  await tester.pump(const Duration(milliseconds: 100));
}

Finder field(String k) =>
    find.descendant(of: find.byKey(ValueKey(k)), matching: find.byType(TextField));

Future<void> tapText(WidgetTester tester, Finder f) async {
  await tester.ensureVisible(f);
  await tester.pump();
  await tester.tap(f);
  await tester.pump(const Duration(milliseconds: 100));
  await tester.pump(const Duration(milliseconds: 300));
}

Future<void> done(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(seconds: 1));
}

void main() {
  test('AuthException messages are friendly', () {
    expect(const AuthException('wrong-password').friendlyMessage,
        contains('not right'));
    expect(const AuthException('zzz').friendlyMessage, contains('Could not'));
  });

  test('NoAuthService is always signed in', () async {
    const s = NoAuthService();
    expect(s.requiresSignIn, isFalse);
    expect(await s.user.first, isNotNull);
  });

  for (final size in [const Size(360, 800), const Size(412, 915)]) {
    for (final mode in Brightness.values) {
      testWidgets('sign in renders ${size.width} ${mode.name} 1.6x',
          (tester) async {
        await pumpApp(tester, const SignInScreen(), FakeAuth(),
            size: size, scale: 1.6, mode: mode);
        expect(find.text('Email'), findsOneWidget);
        expect(find.text('Password'), findsOneWidget);
        await tester.drag(find.byType(SingleChildScrollView).first,
            const Offset(0, -600));
        await tester.pump();
        expect(tester.takeException(), isNull);
        await done(tester);
      });
    }
  }

  testWidgets('validates inline and keeps input', (tester) async {
    final auth = FakeAuth();
    await pumpApp(tester, const SignInScreen(), auth);
    await tester.enterText(field('email'), 'nope');
    await tapText(tester, find.widgetWithText(AirButton, 'Sign in'));
    expect(find.text('Enter a valid email address.'), findsOneWidget);
    expect(find.text('Enter your password.'), findsOneWidget);
    expect(find.text('nope'), findsOneWidget);
    expect(auth.calls, 0);
    await done(tester);
  });

  testWidgets('register needs 6 characters; show toggles password',
      (tester) async {
    final auth = FakeAuth();
    await pumpApp(tester, const SignInScreen(), auth);
    await tapText(tester, find.text('Create account').first);
    await tester.enterText(field('email'), 'a@b.co');
    await tester.enterText(field('password'), '123');
    expect(tester.widget<TextField>(field('password')).obscureText, isTrue);
    await tapText(tester, find.text('Show'));
    expect(tester.widget<TextField>(field('password')).obscureText, isFalse);
    await tapText(tester, find.widgetWithText(AirButton, 'Create account'));
    expect(find.text('Use at least 6 characters.'), findsOneWidget);
    expect(auth.calls, 0);
    await done(tester);
  });

  testWidgets('blocks double submit, shows error, keeps input',
      (tester) async {
    final auth = FakeAuth()
      ..gate = Completer<void>()
      ..fail = const AuthException('wrong-password');
    await pumpApp(tester, const SignInScreen(), auth);
    await tester.enterText(field('email'), 'a@b.co');
    await tester.enterText(field('password'), 'secret1');
    await tapText(tester, find.widgetWithText(AirButton, 'Sign in'));
    await tester.tap(find.byType(AirButton).at(0), warnIfMissed: false);
    await tester.pump();
    expect(auth.calls, 1);
    expect(tester.widget<TextField>(field('email')).enabled, isFalse);
    auth.gate!.complete();
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('not right'), findsOneWidget);
    expect(find.text('a@b.co'), findsOneWidget);
    expect(tester.widget<TextField>(field('email')).enabled, isTrue);
    await done(tester);
  });

  testWidgets('reset link needs a valid email, then confirms', (tester) async {
    final auth = FakeAuth();
    await pumpApp(tester, const SignInScreen(), auth);
    await tapText(tester, find.text('Forgot password?'));
    expect(find.text('Enter a valid email address.'), findsOneWidget);
    await tester.enterText(field('email'), 'a@b.co');
    await tapText(tester, find.text('Forgot password?'));
    expect(auth.resetFor, 'a@b.co');
    expect(find.text('Reset link sent to a@b.co.'), findsOneWidget);
    await done(tester);
  });

  testWidgets('gate shows sign in, then content, account box signs out',
      (tester) async {
    final auth = FakeAuth();
    await pumpApp(
        tester,
        const AuthGate(child: Scaffold(body: AccountBox())),
        auth);
    expect(find.byType(SignInScreen), findsOneWidget);
    await tester.enterText(field('email'), 'me@home.in');
    await tester.enterText(field('password'), 'secret1');
    await tapText(tester, find.widgetWithText(AirButton, 'Sign in'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.byType(SignInScreen), findsNothing);
    expect(find.text('me@home.in'), findsOneWidget);
    await tapText(tester, find.widgetWithText(AirButton, 'Sign out'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.byType(SignInScreen), findsOneWidget);
    await done(tester);
  });
}
