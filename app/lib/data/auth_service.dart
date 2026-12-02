/// Sign-in contract. UI talks only to this; a Firebase implementation can be
/// added later without touching screens.
library;

class AuthUser {
  const AuthUser({required this.uid, this.email, this.displayName});
  final String uid;
  final String? email;
  final String? displayName;
}

/// Typed failure. [code] is a short stable key.
class AuthException implements Exception {
  const AuthException(this.code, [this.message = '']);
  final String code;
  final String message;

  String get friendlyMessage => switch (code) {
        'invalid-email' => 'That email address does not look right.',
        'wrong-password' ||
        'user-not-found' ||
        'invalid-credential' =>
          'The email or password is not right.',
        'email-already-in-use' =>
          'An account with this email already exists. Try signing in.',
        'weak-password' => 'Choose a password with at least 6 characters.',
        'too-many-requests' =>
          'Too many tries. Please wait a few minutes and try again.',
        'network' => 'Cannot reach the sign-in service. Check your internet.',
        'cancelled' => 'Sign-in was cancelled.',
        'user-disabled' => 'This account has been turned off.',
        _ => 'Could not sign in. Please try again.',
      };

  @override
  String toString() => 'AuthException($code: $message)';
}

abstract class AuthService {
  /// False when the app needs no account (demo and local API modes).
  bool get requiresSignIn;

  /// Signed-in user now, null when signed out.
  AuthUser? get current;

  /// Emits [current] on listen, then every change.
  Stream<AuthUser?> get user;

  Future<void> signInEmail(String email, String password);
  Future<void> registerEmail(String email, String password);
  Future<void> sendReset(String email);
  Future<void> signInGoogle();
  Future<void> signOut();
}

/// Always signed in as a local user. Used for demo and api modes.
class NoAuthService implements AuthService {
  const NoAuthService();
  static const _local = AuthUser(uid: 'local', displayName: 'Local user');

  @override
  bool get requiresSignIn => false;
  @override
  AuthUser? get current => _local;
  @override
  Stream<AuthUser?> get user => Stream<AuthUser?>.value(_local);

  @override
  Future<void> signInEmail(String email, String password) async {}
  @override
  Future<void> registerEmail(String email, String password) async {}
  @override
  Future<void> sendReset(String email) async {}
  @override
  Future<void> signInGoogle() async {}
  @override
  Future<void> signOut() async {}
}
