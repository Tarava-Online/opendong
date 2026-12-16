/// What push needs from the phone, without the plugins, so that tests can
/// replace it.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'push_message.dart';

/// A distributor's endpoint with the Web Push keys, base64url without padding.
class PushEndpointData {
  const PushEndpointData({
    required this.url,
    required this.p256dh,
    required this.auth,
  });

  final String url;
  final String p256dh;
  final String auth;
}

/// Registration events of the distributor.
abstract interface class PushDistributorListener {
  void onEndpoint(PushEndpointData endpoint);
  void onRegistrationFailed();
  void onUnregistered();
}

/// The UnifiedPush side.
abstract interface class PushDistributor {
  set listener(PushDistributorListener? listener);

  /// Sets the callbacks of the library; safe to call again.
  Future<void> start();

  /// Package names of the installed distributor apps.
  Future<List<String>> distributors();

  /// The distributor in use, if any.
  Future<String?> current();

  Future<void> use(String distributor);

  /// Asks for an endpoint; it arrives through the [listener].
  Future<void> register();

  Future<void> unregister();
}

/// The name of the built-in receiver among the distributors. A package name
/// always has a dot, so it cannot be one of them.
const builtInDistributorName = 'builtin';

/// A [PushDistributor] that can also receive by itself (ADR-0013).
abstract interface class BuiltInReceiver {
  /// The operator's push server from `GET /v1/me/push`; null: not offered.
  set appServer(String? origin);

  /// Looks for new messages now, if the built-in receiver is in use.
  Future<void> resume();

  /// Whether the built-in receiver keeps a connection open.
  Future<bool> instant();

  /// Switches that connection; on only while the built-in receiver is in use.
  Future<void> setInstant(bool on);
}

/// Local notifications.
abstract interface class PushNotifications {
  /// False when the user does not allow notifications.
  Future<bool> requestPermission();

  /// Shows the generic notification of the notice's category; its payload
  /// comes back on a tap.
  Future<void> show(PushNotice notice);

  /// Reports taps to [onTap]. Returns the payload of the notification that
  /// started the app, if one did.
  Future<String?> listen(void Function(String? payload) onTap);

  /// Removes the notification of [category], if one is showing.
  Future<void> cancel(PushCategory category);

  Future<void> cancelAll();
}

/// The user is looking at what the notification of [category] was about. Best
/// effort: a phone that cannot do it keeps the notification.
void dismissPushNotification(PushPlatform? platform, PushCategory category) {
  if (platform == null) return;
  unawaited(
    Future.sync(
      () => platform.notifications.cancel(category),
    ).catchError((Object _) {}),
  );
}

class PushPlatform {
  const PushPlatform({required this.distributor, required this.notifications});

  final PushDistributor distributor;
  final PushNotifications notifications;
}

/// Null where there is no push (the default, as in widget tests): nothing is
/// shown and nothing is asked. `main` provides the real one.
final pushPlatformProvider = Provider<PushPlatform?>((ref) => null);
