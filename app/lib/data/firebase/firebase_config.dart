/// Firebase settings read from `--dart-define`, so the app builds without
/// google-services.json and without the google-services Gradle plugin.
library;

import 'package:firebase_core/firebase_core.dart';

class FirebaseConfig {
  const FirebaseConfig({
    this.apiKey = '',
    this.appId = '',
    this.projectId = '',
    this.senderId = '',
    this.googleServerClientId = '',
  });

  /// Values baked in at build time.
  factory FirebaseConfig.fromEnvironment() => const FirebaseConfig(
    apiKey: String.fromEnvironment('FIREBASE_API_KEY'),
    appId: String.fromEnvironment('FIREBASE_APP_ID'),
    projectId: String.fromEnvironment('FIREBASE_PROJECT_ID'),
    senderId: String.fromEnvironment('FIREBASE_SENDER_ID'),
    googleServerClientId: String.fromEnvironment('GOOGLE_SERVER_CLIENT_ID'),
  );

  final String apiKey;
  final String appId;
  final String projectId;
  final String senderId;
  final String googleServerClientId;

  /// Names of the dart-defines that are empty. Google's client id is optional
  /// (without it only the Google button fails; email sign-in still works).
  List<String> get missing => [
    if (apiKey.trim().isEmpty) 'FIREBASE_API_KEY',
    if (appId.trim().isEmpty) 'FIREBASE_APP_ID',
    if (projectId.trim().isEmpty) 'FIREBASE_PROJECT_ID',
    if (senderId.trim().isEmpty) 'FIREBASE_SENDER_ID',
  ];

  bool get isComplete => missing.isEmpty;

  FirebaseOptions toOptions() => FirebaseOptions(
    apiKey: apiKey.trim(),
    appId: appId.trim(),
    projectId: projectId.trim(),
    messagingSenderId: senderId.trim(),
  );
}
