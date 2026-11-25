import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// In-memory stand-in for the platform secure storage.
class MemoryKeyValueStore implements SecureKeyValueStore {
  MemoryKeyValueStore([Map<String, String>? initial])
    : data = {...?initial};

  final Map<String, String> data;

  @override
  Future<String?> read(String key) async => data[key];

  @override
  Future<void> write(String key, String value) async => data[key] = value;

  @override
  Future<void> delete(String key) async => data.remove(key);
}

/// One request as seen by the fake HTTP adapter.
class RecordedRequest {
  RecordedRequest(this.method, this.path, this.headers, this.body);

  final String method;
  final String path;
  final Map<String, dynamic> headers;
  final Object? body;

  String? get authorization => headers['Authorization'] as String?;
}

typedef FakeHandler = FutureOr<ResponseBody> Function(RecordedRequest request);

/// A Dio adapter that never touches the network.
class FakeAdapter implements HttpClientAdapter {
  FakeAdapter(this.handler);

  final FakeHandler handler;
  final List<RecordedRequest> requests = [];

  int count(String path) => requests.where((r) => r.path == path).length;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final request = RecordedRequest(
      options.method,
      options.path,
      Map<String, dynamic>.from(options.headers),
      options.data,
    );
    requests.add(request);
    return handler(request);
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody jsonBody(
  int status,
  Object? json, {
  Map<String, List<String>> headers = const {},
}) {
  return ResponseBody.fromString(
    json == null ? '' : jsonEncode(json),
    status,
    headers: {
      Headers.contentTypeHeader: [Headers.jsonContentType],
      ...headers,
    },
  );
}

ResponseBody errorBody(
  int status,
  String code, {
  Map<String, List<String>> headers = const {},
}) => jsonBody(status, {'error': code}, headers: headers);

Dio fakeDio(FakeAdapter adapter) =>
    Dio(BaseOptions(baseUrl: 'https://api.example.org'))
      ..httpClientAdapter = adapter;

/// A profile with a verified email by default; pass `email: null` for a new
/// account that still has to complete the email step.
Map<String, Object?> meJson({
  String name = 'Sara',
  String? email = 'sara@example.org',
  String? pendingEmail,
  String? avatarUrl,
  String? paymentCard,
  String? iban,
}) => {
  'id': '0b9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d11',
  'phone': '+989121234567',
  'display_name': name,
  'email': email,
  'pending_email': pendingEmail,
  'avatar_url': avatarUrl,
  'payment_card': paymentCard,
  'iban': iban,
  'created_at': '2026-11-24T10:00:00Z',
};

Map<String, Object?> sessionJson({
  required String id,
  required String name,
  bool current = false,
}) => {
  'id': id,
  'device_name': name,
  'platform': 'android',
  'created_at': '2026-11-20T08:00:00Z',
  'last_seen_at': '2026-11-24T12:30:00Z',
  'current': current,
};

Map<String, Object?> tokensJson({
  String access = 'access-1',
  String refresh = 'odr1_refresh-1',
}) => {
  'access_token': access,
  'token_type': 'Bearer',
  'expires_in': 600,
  'refresh_token': refresh,
  'refresh_expires_in': 2592000,
};

/// Provider overrides that route all HTTP to [adapter] and storage to [kv].
List<Override> fakeBackendOverrides(
  FakeAdapter adapter, {
  MemoryKeyValueStore? kv,
}) => [
  secureKeyValueStoreProvider.overrideWithValue(kv ?? MemoryKeyValueStore()),
  dioProvider.overrideWithValue(fakeDio(adapter)),
  deviceNameProvider.overrideWithValue(() async => 'Pixel Test'),
];

final Me testMe = Me.fromJson(meJson());

/// Signed in with a profile that has no verified email yet (email step).
class NeedsEmailAuthController extends AuthController {
  @override
  AuthState build() => AuthState.signedIn(user: Me.fromJson(meJson(email: null)));
}

/// Email step re-opened while a code is already on its way (app restart).
class PendingEmailAuthController extends AuthController {
  @override
  AuthState build() => AuthState.signedIn(
    user: Me.fromJson(meJson(email: null, pendingEmail: 'sara@example.org')),
  );
}

/// Auth state fixed to "signed in" (no network), for shell tests.
class SignedInAuthController extends AuthController {
  @override
  AuthState build() => AuthState.signedIn(user: testMe);
}
