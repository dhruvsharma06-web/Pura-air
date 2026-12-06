/// One-shot Firebase start-up. Never throws; returns the failure instead so
/// the app can show a clear screen.
library;

import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/material.dart';

import 'firebase_config.dart';

class FirebaseInitResult {
  const FirebaseInitResult.ok() : error = null;
  const FirebaseInitResult.failed(String this.error);
  final String? error;
  bool get ok => error == null;
}

/// Wording for missing config; shared by the screen and tests.
String missingConfigMessage(List<String> missing) =>
    'Firebase sign-in is turned on but these settings are missing: '
    '${missing.join(', ')}.\n\nPass them with --dart-define when you run or '
    'build the app. See firebase/SETUP.md, "Run the app with Firebase".';

Future<FirebaseInitResult> initFirebase({
  FirebaseConfig? config,
  Future<void> Function(FirebaseOptions options)? initializer,
}) async {
  final cfg = config ?? FirebaseConfig.fromEnvironment();
  if (!cfg.isComplete) {
    return FirebaseInitResult.failed(missingConfigMessage(cfg.missing));
  }
  try {
    final init = initializer ?? (o) => Firebase.initializeApp(options: o);
    await init(cfg.toOptions());
    return const FirebaseInitResult.ok();
  } catch (e) {
    debugPrint('Firebase init failed: $e');
    return const FirebaseInitResult.failed(
      'Firebase could not start. Check the Firebase settings and try again.',
    );
  }
}

/// Shown instead of the app when Firebase is on but cannot start.
class FirebaseSetupErrorApp extends StatelessWidget {
  const FirebaseSetupErrorApp({super.key, required this.message});
  final String message;

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'Pura Air',
    debugShowCheckedModeBanner: false,
    home: Scaffold(
      body: SafeArea(
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Icon(Icons.settings_outlined, size: 40),
                const SizedBox(height: 16),
                const Text(
                  'Sign-in is not set up',
                  style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: 12),
                Text(message, textAlign: TextAlign.center),
              ],
            ),
          ),
        ),
      ),
    ),
  );
}
