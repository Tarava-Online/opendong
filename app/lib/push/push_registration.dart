import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/push_api.dart';
import '../auth/auth_providers.dart';
import 'push_platform.dart';

final pushApiProvider = Provider<PushApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return PushApi(ref.watch(dioProvider));
});

/// Null where there is no push. It does not watch the auth state, so that the
/// auth controller can use it to end a session.
final pushRegistrationProvider = Provider<PushRegistration?>((ref) {
  final platform = ref.watch(pushPlatformProvider);
  if (platform == null) return null;
  return PushRegistration(platform, ref.watch(pushApiProvider));
});

/// This session's subscription on the server and at the distributor.
class PushRegistration {
  PushRegistration(this._platform, this._api);

  /// How long ending a session waits for each step.
  static const releaseTimeout = Duration(seconds: 5);

  final PushPlatform _platform;
  final PushApi _api;
  int _epoch = 0;
  bool _ending = false;
  Future<void> _queue = Future<void>.value();

  /// Changes with every [release]: an upload prepared before is dropped.
  int get epoch => _epoch;

  /// Server changes run one at a time, so that an upload still in flight cannot
  /// land after a later delete.
  Future<T> _serialized<T>(Future<T> Function() operation) {
    final result = _queue.then((_) => operation());
    _queue = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  /// Sends [endpoint] to the server. False when [release] ran since [epoch] was
  /// read.
  Future<bool> upload(PushEndpointData endpoint, {required int epoch}) =>
      _serialized(() async {
        if (_ending || epoch != _epoch) return false;
        await _api.subscribe(
          endpoint: endpoint.url,
          p256dh: endpoint.p256dh,
          auth: endpoint.auth,
        );
        return epoch == _epoch;
      });

  /// Deletes the server subscription; throws when the server did not do it.
  Future<void> unsubscribe() => _serialized(_api.unsubscribe);

  /// [release] for a session that is ending: nothing is uploaded afterwards,
  /// also not an endpoint that arrives while the delete is still running.
  Future<void> endSession({required bool deleteSubscription}) {
    _ending = true;
    return release(deleteSubscription: deleteSubscription);
  }

  /// A user is signed in again: uploads are allowed.
  void open() => _ending = false;

  /// Unregisters from the distributor and, with [deleteSubscription] (the
  /// session must still be valid), deletes the server subscription. Never
  /// throws and never hangs.
  Future<void> release({required bool deleteSubscription}) async {
    _epoch++;
    if (deleteSubscription) await _quietly(unsubscribe);
    await _quietly(_platform.distributor.unregister);
    await _quietly(_platform.notifications.cancelAll);
  }

  Future<void> _quietly(Future<void> Function() operation) async {
    try {
      await operation().timeout(releaseTimeout);
    } on Object {
      // A failure never blocks logout. The server drops the subscription of a
      // revoked session by itself.
    }
  }
}
