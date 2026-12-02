/// Repository contract between the UI and any backend (REST or simulator).
library;

import 'models.dart';

/// Health of the data link, as seen by the UI.
enum ConnectionStatus {
  /// Last fetch succeeded.
  live,

  /// Recent fetches failed but we still show the last good data.
  stale,

  /// Repeated failures, or no data has ever loaded.
  offline,
}

/// Typed error for every failed repository call.
class ApiException implements Exception {
  const ApiException(this.code, this.message, {this.details = const [], this.statusCode, this.cause});

  /// Contract codes (INVALID_INPUT, UNAUTHORIZED, ...) plus client-side
  /// NETWORK, TIMEOUT and BAD_RESPONSE.
  final String code;

  /// Server (or client) message, may be technical.
  final String message;
  final List<Map<String, dynamic>> details;
  final int? statusCode;
  final Object? cause;

  /// Text that is safe to show to a person.
  String get friendlyMessage => switch (code) {
        'INVALID_INPUT' => message.isNotEmpty ? message : 'Some of the details look wrong. Please check and try again.',
        'UNAUTHORIZED' => 'You are signed out. Please sign in again.',
        'FORBIDDEN' => 'You do not have permission to do that.',
        'NOT_FOUND' => 'We could not find that device.',
        'CONFLICT' => message.isNotEmpty ? message : 'That device is already claimed.',
        'PAYLOAD_TOO_LARGE' => 'That request was too large.',
        'RATE_LIMITED' => 'Too many tries. Please wait a minute and try again.',
        'UPSTREAM_UNAVAILABLE' => 'The service is busy right now. Please try again shortly.',
        'TIMEOUT' => 'The connection timed out. Check your internet and try again.',
        'NETWORK' => 'Cannot reach Pura Air. Check your internet connection.',
        'BAD_RESPONSE' => 'We got an unexpected reply from the service.',
        _ => 'Something went wrong. Please try again.',
      };

  @override
  String toString() => 'ApiException($code${statusCode == null ? '' : ' $statusCode'}: $message)';
}

abstract class AirRepository {
  /// Emits the latest list immediately on listen (if any), then on every
  /// update. Errors are emitted only while no good data exists yet.
  Stream<List<Snapshot>> watchDevices();

  /// Same data as [watchDevices] filtered to one device. Emits an
  /// [ApiException] NOT_FOUND if the device disappears.
  Stream<Snapshot> watchDevice(String id);

  /// Current link health and its changes.
  ConnectionStatus get connection;
  Stream<ConnectionStatus> get connectionChanges;

  /// Last error that made the link degrade, null while healthy.
  Object? get lastError;

  Future<History> history(String id, HistoryRange range);

  Future<Controls> setControls(
    String id, {
    required ControlMode mode,
    bool? fan,
    bool? mist,
  });

  Future<Snapshot> claim({
    required String deviceId,
    required String claimCode,
    required String name,
    required String room,
  });

  Future<ShareCode> share(String id);
  Future<Snapshot> join(String code);
  Future<List<Member>> members(String id);
  Future<void> removeMember(String id, String uid);
  Future<Snapshot> rename(String id, {String? name, String? room});
  Future<void> remove(String id);

  Future<AlertPrefs> getAlerts();
  Future<AlertPrefs> putAlerts(AlertPrefs prefs);
  Future<List<AppEvent>> events({int limit = 50});

  /// Fetch now (resets backoff).
  Future<void> refresh();

  /// Stop background work (app in background). Cached data is kept.
  void pause();

  /// Resume and refresh immediately.
  void resume();

  /// Release everything. Safe to call twice.
  void dispose();
}
