/// The plugin side of [PushPlatform]. It runs also when a push starts the app
/// without a screen, so nothing here may import the API client or the session.
library;

import 'dart:async';
import 'dart:typed_data';
import 'dart:ui' show Locale;

import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:unifiedpush/unifiedpush.dart';

import '../l10n/gen/app_localizations.dart';
import 'push_message.dart';
import 'push_platform.dart';

/// The name of our one registration at the distributor.
const _instance = 'dongino';

/// base64url without padding, as the server wants the keys.
String _base64Url(String value) =>
    value.replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');

class UnifiedPushDistributor implements PushDistributor {
  UnifiedPushDistributor(this._onMessage);

  final Future<void> Function(Uint8List content, bool decrypted) _onMessage;
  Future<void>? _started;

  @override
  PushDistributorListener? listener;

  @override
  Future<void> start() => _started ??= _initialize();

  Future<void> _initialize() async {
    try {
      await UnifiedPush.initialize(
        onNewEndpoint: (PushEndpoint endpoint, String instance) {
          final keys = endpoint.pubKeySet;
          // Without keys the server cannot encrypt for this phone.
          if (keys == null) {
            listener?.onRegistrationFailed();
            return;
          }
          listener?.onEndpoint(
            PushEndpointData(
              url: endpoint.url,
              p256dh: _base64Url(keys.pubKey),
              auth: _base64Url(keys.auth),
            ),
          );
        },
        onRegistrationFailed: (FailedReason reason, String instance) {
          listener?.onRegistrationFailed();
        },
        onUnregistered: (String instance) {
          listener?.onUnregistered();
        },
        onMessage: (PushMessage message, String instance) {
          unawaited(_onMessage(message.content, message.decrypted));
        },
        onTempUnavailable: (String instance) {},
      );
    } on Object {
      _started = null;
      rethrow;
    }
  }

  @override
  Future<List<String>> distributors() => UnifiedPush.getDistributors();

  @override
  Future<String?> current() => UnifiedPush.getDistributor();

  @override
  Future<void> use(String distributor) async {
    await UnifiedPush.saveDistributor(distributor);
  }

  @override
  Future<void> register() async {
    await UnifiedPush.register(instance: _instance);
  }

  @override
  Future<void> unregister() async {
    await UnifiedPush.unregister(_instance);
  }
}

class LocalPushNotifications implements PushNotifications {
  final _plugin = FlutterLocalNotificationsPlugin();
  void Function(String? payload)? _onTap;
  Future<void>? _ready;

  /// One notification per category: a new one replaces the one of its category
  /// that still shows.
  static int _id(PushCategory category) => switch (category) {
    PushCategory.updates => 1,
    PushCategory.messages => 2,
    PushCategory.files => 3,
  };

  Future<void> _initialize() => _ready ??= _plugin
      .initialize(
        settings: const InitializationSettings(
          // res/drawable/ic_notification.xml, kept by res/raw/keep.xml.
          android: AndroidInitializationSettings('ic_notification'),
        ),
        onDidReceiveNotificationResponse: (response) {
          _onTap?.call(response.payload);
        },
      )
      .then<void>((_) {});

  @override
  Future<bool> requestPermission() async {
    await _initialize();
    final android = _plugin
        .resolvePlatformSpecificImplementation<
          AndroidFlutterLocalNotificationsPlugin
        >();
    return await android?.requestNotificationsPermission() ?? false;
  }

  @override
  Future<void> show(PushNotice notice) async {
    await _initialize();
    // The app is Persian whatever the phone's language is (see app.dart).
    final l10n = lookupAppLocalizations(const Locale('fa'));
    final category = notice.kind.category;
    // A channel each, so that each can be muted in the phone's settings.
    final (channelId, channelName, body) = switch (category) {
      PushCategory.updates => (
        'updates',
        l10n.pushChannelName,
        l10n.pushNotificationBody,
      ),
      PushCategory.messages => (
        'messages',
        l10n.pushMessagesChannelName,
        l10n.pushMessagesBody,
      ),
      PushCategory.files => (
        'files',
        l10n.pushFilesChannelName,
        l10n.pushFilesBody,
      ),
    };
    await _plugin.show(
      id: _id(category),
      title: l10n.appName,
      body: body,
      notificationDetails: NotificationDetails(
        android: AndroidNotificationDetails(channelId, channelName),
      ),
      payload: notice.toPayload(),
    );
  }

  @override
  Future<void> cancel(PushCategory category) async {
    await _initialize();
    await _plugin.cancel(id: _id(category));
  }

  @override
  Future<String?> listen(void Function(String? payload) onTap) async {
    _onTap = onTap;
    await _initialize();
    final launch = await _plugin.getNotificationAppLaunchDetails();
    if (launch == null || !launch.didNotificationLaunchApp) return null;
    return launch.notificationResponse?.payload;
  }

  @override
  Future<void> cancelAll() async {
    await _initialize();
    await _plugin.cancelAll();
  }
}
