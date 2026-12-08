/// What push needs from the phone, without the plugins, so that tests can
/// replace it.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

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
}

/// Local notifications.
abstract interface class PushNotifications {
  /// False when the user does not allow notifications.
  Future<bool> requestPermission();

  /// Shows the one generic notification; [payload] comes back on a tap.
  Future<void> show(String payload);

  /// Reports taps to [onTap]. Returns the payload of the notification that
  /// started the app, if one did.
  Future<String?> listen(void Function(String? payload) onTap);

  Future<void> cancelAll();
}

class PushPlatform {
  const PushPlatform({required this.distributor, required this.notifications});

  final PushDistributor distributor;
  final PushNotifications notifications;
}

/// Null where there is no push (the default, as in widget tests): nothing is
/// shown and nothing is asked. `main` provides the real one.
final pushPlatformProvider = Provider<PushPlatform?>((ref) => null);
