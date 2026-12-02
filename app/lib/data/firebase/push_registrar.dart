/// Registers this device's FCM token with the server. Every failure is logged
/// and swallowed: push must never block sign-in or sign-out.
library;

// The server sends with classic FCM registration tokens, so the deprecated
// getToken/onTokenRefresh/deleteToken are used on purpose (the replacement
// returns installation IDs instead).
// ignore_for_file: deprecated_member_use

import 'dart:async';
import 'dart:convert';

import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../api_repository.dart';

abstract interface class PushMessaging {
  /// True when notifications are already allowed. Never prompts.
  Future<bool> isPermitted();

  /// Shows the system prompt (first time only). True if allowed.
  Future<bool> requestPermission();
  Future<String?> getToken();
  Stream<String> get onTokenRefresh;
  Future<void> deleteToken();
}

abstract interface class PushApi {
  Future<void> put(String token);
  Future<void> delete(String token);
}

class FcmMessaging implements PushMessaging {
  FcmMessaging([FirebaseMessaging? fm])
    : _fm = fm ?? FirebaseMessaging.instance;
  final FirebaseMessaging _fm;

  static bool _ok(AuthorizationStatus s) =>
      s == AuthorizationStatus.authorized ||
      s == AuthorizationStatus.provisional;

  @override
  Future<bool> isPermitted() async =>
      _ok((await _fm.getNotificationSettings()).authorizationStatus);

  @override
  Future<bool> requestPermission() async =>
      _ok((await _fm.requestPermission()).authorizationStatus);

  @override
  Future<String?> getToken() => _fm.getToken();

  @override
  Stream<String> get onTokenRefresh => _fm.onTokenRefresh;

  @override
  Future<void> deleteToken() => _fm.deleteToken();
}

/// PUT / DELETE /api/v1/me/push-token with the user's bearer token.
class HttpPushApi implements PushApi {
  HttpPushApi({
    required AuthTokenProvider tokens,
    String? baseUrl,
    http.Client? client,
  }) : _tokens = tokens,
       _base = _normalize(baseUrl ?? kApiUrl),
       _client = client ?? http.Client();

  final AuthTokenProvider _tokens;
  final String _base;
  final http.Client _client;

  static String _normalize(String url) {
    var u = url.trim();
    while (u.endsWith('/')) {
      u = u.substring(0, u.length - 1);
    }
    return u.endsWith('/api/v1') ? u : '$u/api/v1';
  }

  Future<void> _send(String method, Map<String, Object?> body) async {
    final bearer = await _tokens.token();
    final req = http.Request(method, Uri.parse('$_base/me/push-token'))
      ..headers['Content-Type'] = 'application/json'
      ..body = jsonEncode(body);
    if (bearer != null) req.headers['Authorization'] = 'Bearer $bearer';
    final res = await http.Response.fromStream(
      await _client.send(req).timeout(const Duration(seconds: 10)),
    );
    if (res.statusCode >= 400)
      throw StateError('push-token $method -> ${res.statusCode}');
  }

  @override
  Future<void> put(String token) =>
      _send('PUT', {'token': token, 'platform': 'android'});

  @override
  Future<void> delete(String token) => _send('DELETE', {'token': token});
}

class PushRegistrar {
  PushRegistrar({
    required PushMessaging messaging,
    required PushApi api,
    void Function(String message)? log,
  }) : _fm = messaging,
       _api = api,
       _log = log ?? ((m) => debugPrint(m));

  final PushMessaging _fm;
  final PushApi _api;
  final void Function(String) _log;
  StreamSubscription<String>? _refresh;
  String? _registered;

  /// After sign-in: registers only if the user already allowed notifications.
  Future<void> registerIfPermitted() async {
    try {
      if (!await _fm.isPermitted()) return;
      await _register();
    } catch (e) {
      _log('Push registration failed: $e');
    }
  }

  /// When the user turns alerts on: asks permission, then registers.
  /// Returns whether notifications are allowed.
  Future<bool> enableAlerts() async {
    try {
      if (!await _fm.requestPermission()) return false;
      await _register();
      return true;
    } catch (e) {
      _log('Enabling push failed: $e');
      return false;
    }
  }

  Future<void> _register() async {
    final token = await _fm.getToken();
    if (token != null && token.isNotEmpty) {
      _registered = token;
      await _api.put(token);
    }
    _refresh ??= _fm.onTokenRefresh.listen((t) async {
      try {
        _registered = t;
        await _api.put(t);
      } catch (e) {
        _log('Push token refresh failed: $e');
      }
    }, onError: (Object e) => _log('Push token stream error: $e'));
  }

  /// Before sign-out: removes this device's token. Failures are logged.
  Future<void> unregister() async {
    await _refresh?.cancel();
    _refresh = null;
    try {
      final token = _registered ?? await _fm.getToken();
      if (token != null && token.isNotEmpty) await _api.delete(token);
    } catch (e) {
      _log('Push token delete failed: $e');
    }
    _registered = null;
    try {
      await _fm.deleteToken();
    } catch (e) {
      _log('Push token local delete failed: $e');
    }
  }
}
