/// The app as its own UnifiedPush distributor (ADR-0013), offered next to the
/// installed ones.
library;

import 'dart:async';
import 'dart:math';

import 'package:webpush_encryption/webpush_encryption.dart';

import 'builtin_job.dart';
import 'builtin_poller.dart';
import 'builtin_store.dart';
import 'instant_service.dart';
import 'push_platform.dart';

const _topicLetters =
    'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';

String _newTopic() {
  final random = Random.secure();
  return 'up${List.generate(12, (_) => _topicLetters[random.nextInt(_topicLetters.length)]).join()}';
}

/// The distributor apps and the built-in receiver as one [PushDistributor]. The
/// built-in one is in use exactly when it has a stored subscription.
class CombinedDistributor implements PushDistributor, BuiltInReceiver {
  CombinedDistributor({
    required this._apps,
    required this._store,
    required this._poller,
    required this._scheduler,
    this._service = const AndroidInstantService(),
  });

  final PushDistributor _apps;
  final BuiltInPushStore _store;
  final BuiltInPoller _poller;
  final PushJobScheduler _scheduler;
  final InstantService _service;
  PushDistributorListener? _listener;
  String? _appServer;

  /// The built-in receiver was chosen and has not registered yet.
  bool _chosen = false;
  Future<void> _queue = Future<void>.value();

  /// Changes of the stored subscription run one at a time, so that a
  /// registration still running cannot bring back what an unregister removed.
  Future<T> _serialized<T>(Future<T> Function() operation) {
    final result = _queue.then((_) => operation());
    _queue = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  @override
  set listener(PushDistributorListener? listener) {
    _listener = listener;
    _apps.listener = listener;
  }

  @override
  set appServer(String? origin) =>
      _appServer = origin != null && isPushOrigin(origin) ? origin : null;

  @override
  Future<void> start() => _apps.start();

  @override
  Future<List<String>> distributors() async => [
    ...await _apps.distributors(),
    if (_appServer != null) builtInDistributorName,
  ];

  /// The stored subscription. Storage that cannot be read does not stop a phone
  /// that is on a distributor app.
  Future<BuiltInSubscription?> _stored() async {
    try {
      return await _store.read();
    } on Exception {
      if (await _apps.current() != null) return null;
      rethrow;
    }
  }

  @override
  Future<String?> current() async =>
      await _stored() != null ? builtInDistributorName : _apps.current();

  @override
  Future<void> use(String distributor) async {
    _chosen = distributor == builtInDistributorName;
    if (_chosen) return;
    await _serialized(_forget);
    await _apps.use(distributor);
  }

  @override
  Future<void> register() async {
    final handled = await _serialized(() async {
      final stored = await _stored();
      if (!_chosen && stored == null) return false;
      final origin = _appServer;
      if (origin == null) {
        // The server no longer offers it: nothing may be polled.
        await _forget();
        _listener?.onUnregistered();
        return true;
      }
      var subscription = stored;
      var keys = stored?.origin == origin ? await _keysOf(stored!) : null;
      if (keys == null) {
        keys = await WebPushKeySet.newKeyPair();
        subscription = BuiltInSubscription(
          origin: origin,
          topic: _newTopic(),
          keys: keys.serialize,
        );
        await _store.write(subscription);
      }
      await _scheduler.schedule();
      if (await _store.readInstant()) {
        // A service that runs listens to the old topic.
        if (!identical(subscription, stored)) await _stopService();
        await _startService();
      }
      _listener?.onEndpoint(
        PushEndpointData(
          url: subscription!.endpoint,
          // The server takes base64url without padding.
          p256dh: keys.publicKey.p256dh.replaceAll('=', ''),
          auth: keys.publicKey.auth.replaceAll('=', ''),
        ),
      );
      return true;
    });
    if (!handled) await _apps.register();
  }

  Future<WebPushKeySet?> _keysOf(BuiltInSubscription subscription) async {
    try {
      return await WebPushKeySet.deserialize(subscription.keys);
    } on Object {
      return null; // unusable: new ones are made
    }
  }

  Future<void> _forget() async {
    try {
      await _store.wipe();
    } finally {
      await _stopService();
      try {
        await _scheduler.cancel();
      } on Object {
        // A job left behind finds no subscription and ends itself.
      }
    }
  }

  Future<void> _startService() async {
    try {
      await _service.start();
    } on Object {
      // The periodic job goes on; tried again when the app is next opened.
    }
  }

  Future<void> _stopService() async {
    try {
      await _service.stop();
    } on Object {
      // A service left behind finds no subscription and ends itself.
    }
  }

  @override
  Future<bool> instant() async =>
      await _stored() != null && await _store.readInstant();

  @override
  Future<void> setInstant(bool on) => _serialized(() async {
    if (!on) {
      try {
        await _store.writeInstant(false);
      } finally {
        await _stopService();
      }
      return;
    }
    if (await _store.read() == null) return;
    // Before the start: the service's listener reads the flag.
    await _store.writeInstant(true);
    await _startService();
  });

  @override
  Future<void> unregister() async {
    _chosen = false;
    try {
      await _serialized(_forget);
    } finally {
      await _apps.unregister();
    }
  }

  @override
  Future<void> resume() async {
    // With the other changes, so that nothing starts after an unregister.
    final inUse = await _serialized(() async {
      if (await _store.read() == null) return false;
      await _scheduler.schedule();
      if (await _store.readInstant()) await _startService();
      return true;
    });
    if (inUse) await _poller.poll();
  }
}
