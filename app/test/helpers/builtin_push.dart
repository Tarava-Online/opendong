import 'dart:convert';
import 'dart:typed_data';

import 'package:dongino/push/builtin_distributor.dart';
import 'package:dongino/push/builtin_job.dart';
import 'package:dongino/push/builtin_poller.dart';
import 'package:dongino/push/builtin_store.dart';
import 'package:dongino/push/instant_service.dart';
import 'package:webpush_encryption/webpush_encryption.dart';

import 'fakes.dart';
import 'push.dart';

const noticePayload =
    '{"v": 1, "kind": "event_finalized",'
    ' "group_id": "11111111-1111-1111-1111-111111111111",'
    ' "id": "22222222-2222-2222-2222-222222222222"}';

class FakeScheduler implements PushJobScheduler {
  bool scheduled = false;
  int cancels = 0;

  @override
  Future<void> schedule() async => scheduled = true;

  @override
  Future<void> cancel() async {
    scheduled = false;
    cancels++;
  }
}

class FakeInstantService implements InstantService {
  /// `start` and `stop`, in order.
  final calls = <String>[];

  bool get running => calls.lastOrNull == 'start';

  @override
  Future<void> start() async => calls.add('start');

  @override
  Future<void> stop() async => calls.add('stop');
}

/// The real combined distributor over a fake phone: no distributor app unless
/// [apps] says so.
class BuiltInFakes {
  BuiltInFakes({
    FakeDistributor? apps,
    FakeNotifications? notifications,
  }) : apps = apps ?? (FakeDistributor()..installed = []),
       notifications = notifications ?? FakeNotifications();

  final FakeDistributor apps;
  final FakeNotifications notifications;
  final storage = MemoryKeyValueStore();
  final scheduler = FakeScheduler();
  final service = FakeInstantService();

  /// What the push server holds: one JSON line each.
  final lines = <String>[];
  final fetched = <Uri>[];
  Future<void> Function()? duringFetch;

  late final store = BuiltInPushStore(storage);
  late final poller = BuiltInPoller(
    store,
    notifications,
    fetch: (url) async {
      fetched.add(url);
      await duringFetch?.call();
      return lines.join('\n');
    },
  );
  late final distributor = CombinedDistributor(
    apps: apps,
    store: store,
    poller: poller,
    scheduler: scheduler,
    service: service,
  );
}

/// [text] encrypted for [subscription], as the Open Dong server does it.
Future<Uint8List> encryptFor(
  BuiltInSubscription subscription,
  String text,
) async {
  final keys = await WebPushKeySet.deserialize(subscription.keys);
  return WebPush().encrypt(
    serverKeys: await WebPushKeySet.newKeyPair(),
    clientKeys: keys.publicKey,
    plaintext: utf8.encode(text),
  );
}

/// A line of the ntfy stream.
String ntfyLine(
  BuiltInSubscription subscription,
  String id,
  Uint8List body, {
  int time = 1000,
}) => jsonEncode({
  'id': id,
  'time': time,
  'event': 'message',
  'topic': subscription.topic,
  'message': base64.encode(body),
  'encoding': 'base64',
});
