import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api_repository.dart';
import '../data/auth_service.dart';
import '../data/firebase/auth_backend.dart';
import '../data/firebase/firebase_auth_service.dart';
import '../data/firebase/firebase_config.dart';
import '../data/firebase/firebase_token_provider.dart';
import '../data/firebase/push_registrar.dart';
import 'providers.dart';

/// Only read in BACKEND=firebase, after main() has initialised Firebase.
final firebaseBackendProvider = Provider<AuthBackend>(
  (ref) => FirebaseAuthBackend(),
);

final Provider<PushRegistrar> pushRegistrarProvider = Provider<PushRegistrar>(
  (ref) => PushRegistrar(
    messaging: FcmMessaging(),
    api: HttpPushApi(tokens: ref.watch(firebaseTokenProviderProvider)),
  ),
);

/// Bearer tokens for the API; signs out after repeated 401s.
final Provider<AuthTokenProvider> firebaseTokenProviderProvider = Provider<AuthTokenProvider>((ref) {
  final backend = ref.watch(firebaseBackendProvider);
  return FirebaseTokenProvider(
    backend,
    onSignOut: () => ref.read(authServiceProvider).signOut(),
  );
});

/// Override with a real service when accounts are enabled.
final Provider<AuthService> authServiceProvider = Provider<AuthService>((ref) {
  if (ref.watch(backendModeProvider) != BackendMode.firebase) {
    return const NoAuthService();
  }
  final service = FirebaseAuthService(
    backend: ref.watch(firebaseBackendProvider),
    google: GoogleSignInTokenSource(
      serverClientId: FirebaseConfig.fromEnvironment().googleServerClientId,
    ),
    push: ref.watch(pushRegistrarProvider),
  );
  ref.onDispose(service.dispose);
  return service;
});

/// Asks for notification permission when alerts are on: when the user turns
/// them on (off to on), and once per signed-in account when the settings first
/// load already on (alerts default to on, so a fresh install would otherwise
/// never ask and never register for push). No-op outside Firebase mode.
/// Watch once near the app root.
final alertsPermissionProvider = Provider<void>((ref) {
  if (ref.watch(backendModeProvider) != BackendMode.firebase) return;
  final askedFor = <String>{};
  ref.listen(alertsProvider, (previous, next) {
    final before = previous?.value;
    final after = next.value;
    if (after == null || !after.enabled) return;
    final turnedOn = before != null && !before.enabled;
    final uid = ref.read(authUidProvider);
    final firstLoadForAccount = uid != null && !askedFor.contains(uid);
    if (!turnedOn && !firstLoadForAccount) return;
    if (uid != null) askedFor.add(uid);
    ref.read(pushRegistrarProvider).enableAlerts();
  });
});

/// Current user; starts at the service's current value so there is no flash.
final authUserProvider = StreamProvider<AuthUser?>((ref) async* {
  final s = ref.watch(authServiceProvider);
  yield s.current;
  yield* s.user;
});

/// Signed-in user id, or null when signed out. Everything that belongs to one
/// account (repository, selection, alerts, controls) is keyed to this, so a
/// sign-out or account switch can never show the previous user's data.
final Provider<String?> authUidProvider = Provider<String?>((ref) {
  final svc = ref.watch(authServiceProvider);
  final u = ref.watch(authUserProvider);
  return u.hasValue ? u.value?.uid : svc.current?.uid;
});
