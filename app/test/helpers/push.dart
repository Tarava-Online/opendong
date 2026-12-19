import 'package:dio/dio.dart';
import 'package:dongino/push/push_message.dart';
import 'package:dongino/push/push_platform.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

import 'fakes.dart';
import 'profile.dart';

const pushEndpoint = PushEndpointData(
  url: 'https://ntfy.example.org/upAbc123?up=1',
  p256dh: 'BPublicKey',
  auth: 'AuthSecret',
);

const pushServer = 'https://ntfy.example.org';

class FakeDistributor implements PushDistributor {
  @override
  PushDistributorListener? listener;

  List<String> installed = ['io.heckel.ntfy'];
  String? chosen;

  /// What a registration answers with; null = it fails.
  PushEndpointData? endpoint = pushEndpoint;

  int registrations = 0;
  int unregistrations = 0;
  bool failUnregister = false;

  @override
  Future<void> start() async {}

  @override
  Future<List<String>> distributors() async => installed;

  @override
  Future<String?> current() async => chosen;

  @override
  Future<void> use(String distributor) async => chosen = distributor;

  @override
  Future<void> register() async {
    registrations++;
    final answer = endpoint;
    if (answer == null) {
      listener?.onRegistrationFailed();
    } else {
      listener?.onEndpoint(answer);
    }
  }

  @override
  Future<void> unregister() async {
    unregistrations++;
    if (failUnregister) throw Exception('no distributor');
    chosen = null;
  }
}

class FakeNotifications implements PushNotifications {
  bool allowed = true;
  int permissionRequests = 0;
  /// The payloads of what was shown.
  final shown = <String>[];
  final cancelled = <PushCategory>[];
  int cancels = 0;

  /// The payload of the notification that started the app.
  String? launchPayload;
  void Function(String? payload)? onTap;

  @override
  Future<bool> requestPermission() async {
    permissionRequests++;
    return allowed;
  }

  @override
  Future<void> show(PushNotice notice) async => shown.add(notice.toPayload());

  @override
  Future<void> cancel(PushCategory category) async => cancelled.add(category);

  @override
  Future<String?> listen(void Function(String? payload) onTap) async {
    this.onTap = onTap;
    return launchPayload;
  }

  @override
  Future<void> cancelAll() async => cancels++;
}

/// The profile fakes with push: a server with the push endpoints and a phone
/// with a distributor.
class PushFakes {
  PushFakes() {
    profile = ProfileFakes(_answer);
  }

  late final ProfileFakes profile;
  final distributor = FakeDistributor();
  final notifications = FakeNotifications();

  bool enabled = true;
  bool subscribed = false;

  /// The operator's own push server; null = the field is left out.
  String? appServer;

  /// An older server: no push endpoints.
  bool missing = false;

  /// The error code `PUT` answers with, and its status.
  (int, String)? putError;
  bool failDelete = false;

  /// `METHOD path`, in order, of every request but the profile load.
  List<String> get log => [for (final r in profile.calls) '${r.method} ${r.path}'];

  Iterable<RecordedRequest> get puts =>
      profile.calls.where((r) => r.method == 'PUT');

  PushPlatform get platform =>
      PushPlatform(distributor: distributor, notifications: notifications);

  List<Override> get overrides => [
    ...profile.overrides,
    pushPlatformProvider.overrideWithValue(platform),
  ];

  /// Further reads the server answers, by path.
  final gets = <String, Object>{};

  ResponseBody _answer(RecordedRequest r) {
    if (r.path == '/v1/auth/logout') return jsonBody(204, null);
    if (missing) return jsonBody(404, {'detail': 'Not Found'});
    if (r.method == 'GET' && gets.containsKey(r.path)) {
      return jsonBody(200, gets[r.path]);
    }
    switch ((r.method, r.path)) {
      case ('GET', '/v1/me/push'):
        return jsonBody(200, {
          'enabled': enabled,
          'subscribed': subscribed,
          'servers': enabled ? [pushServer] : <String>[],
          'app_server': ?appServer,
        });
      case ('PUT', '/v1/me/push/subscription'):
        final error = putError;
        if (error != null) return errorBody(error.$1, error.$2);
        subscribed = true;
        return jsonBody(204, null);
      case ('DELETE', '/v1/me/push/subscription'):
        if (failDelete) return errorBody(503, 'unavailable');
        subscribed = false;
        return jsonBody(204, null);
    }
    return errorBody(404, 'not_found');
  }
}
