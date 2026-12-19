import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/api/group_models.dart';
import 'package:dongino/events/event_providers.dart';
import 'package:dongino/features/events/home_summary.dart';
import 'package:dongino/events/map_cache.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter_map/flutter_map.dart';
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

  @override
  Future<Set<String>> keyNames() async => data.keys.toSet();
}

/// One request as seen by the fake HTTP adapter.
class RecordedRequest {
  RecordedRequest(this.method, this.path, this.headers, this.body, {Uri? uri})
    : uri = uri ?? Uri.parse(path);

  /// The full address, with the query.
  final Uri uri;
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

  /// Runs after a request is recorded and before it is answered; lets a test
  /// make something happen while the app waits for the answer.
  Future<void> Function(RecordedRequest request)? beforeAnswer;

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
      uri: options.uri,
    );
    requests.add(request);
    await beforeAnswer?.call(request);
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
  String id = '0b9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d11',
}) => {
  'id': id,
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

/// Nothing on disk; counts how often it was cleared.
class FakeMapTileCache extends MapTileCache {
  int clears = 0;

  @override
  MapCachingProvider providerFor(String tileUrl) =>
      const DisabledMapCachingProvider();

  @override
  Future<void> clear() async => clears++;
}

/// Provider overrides that route all HTTP to [adapter] and storage to [kv].
///
/// The user is in one group and nothing is asked about it, unless
/// [liveGroups]: then groups come from [adapter] like everything else.
List<Override> fakeBackendOverrides(
  FakeAdapter adapter, {
  MemoryKeyValueStore? kv,
  bool liveGroups = false,
  MapTileCache? mapCache,
  GroupsController Function()? groups,
}) => [
  mapTileCacheProvider.overrideWithValue(mapCache ?? FakeMapTileCache()),
  secureKeyValueStoreProvider.overrideWithValue(kv ?? MemoryKeyValueStore()),
  dioProvider.overrideWithValue(fakeDio(adapter)),
  deviceNameProvider.overrideWithValue(() async => 'Pixel Test'),
  if (!liveGroups) ...[
    groupsControllerProvider.overrideWith(groups ?? FixedGroupsController.new),
    eventListProvider.overrideWith(EmptyEventListController.new),
    homeSummaryProvider.overrideWithValue((balance: null, fund: null)),
  ],
];

/// A group without events, without any request.
class EmptyEventListController extends EventListController {
  @override
  EventListState build() => const EventListState(events: []);

  @override
  Future<void> refresh() async {}

  @override
  Future<void> loadMore() async {}
}

Map<String, Object?> groupJson({
  String id = 'g1',
  String name = 'رفقای کوه',
  String role = 'admin',
  String myPersonId = 'p1',
  String? custodianId,
  int members = 2,
  int people = 3,
}) => {
  'id': id,
  'name': name,
  'currency': 'IRT',
  'custodian_person_id': custodianId,
  'created_at': '2026-11-20T08:00:00Z',
  'my_person_id': myPersonId,
  'my_role': role,
  'member_count': members,
  'people_count': people,
};

/// A user with one group, without any request.
class FixedGroupsController extends GroupsController {
  @override
  GroupsState build() =>
      GroupsState(groups: [Group.fromJson(groupJson())], selectedId: 'g1');

  @override
  Future<void> refresh() async {}

  @override
  Future<void> refreshInvites() async {}
}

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
