/// Bearer tokens from the signed-in Firebase user.
library;

import '../api_repository.dart';
import 'auth_backend.dart';

/// [ApiRepository] retries once with `forceRefresh: true` after a 401 and
/// names the token the server refused.
///
/// * Parallel 401s share one refresh.
/// * A 401 for an older token than the one we already refreshed to just gets
///   the current token back.
/// * Only when the token from our own forced refresh is itself refused is the
///   session treated as bad, and the user is signed out.
class FirebaseTokenProvider implements AuthTokenProvider {
  FirebaseTokenProvider(this._backend, {Future<void> Function()? onSignOut})
      : _signOut = onSignOut ?? _backend.signOut;

  final AuthBackend _backend;
  final Future<void> Function() _signOut;
  Future<String?>? _refreshing;
  String? _refreshed;

  @override
  Future<String?> token({bool forceRefresh = false, String? rejected}) async {
    if (!forceRefresh) return _backend.idToken();
    final inflight = _refreshing;
    if (inflight != null) return inflight;
    if (rejected != null && rejected == _refreshed) {
      _refreshed = null;
      try {
        await _signOut();
      } catch (_) {
        // Nothing more to do; callers see a missing token.
      }
      return null;
    }
    if (rejected != null && _refreshed != null && rejected != _refreshed) {
      // Late 401 for a token we have already replaced.
      return _backend.idToken();
    }
    final f = _backend.idToken(forceRefresh: true);
    _refreshing = f;
    try {
      final t = await f;
      _refreshed = t;
      return t;
    } finally {
      _refreshing = null;
    }
  }
}
