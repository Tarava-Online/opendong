/// What the Android service of instant mode runs, in an engine without a screen
/// (ADR-0013). Like the periodic job: no API client, no session, no token (a
/// test checks the imports).
library;

import 'dart:async';
import 'dart:ui' show DartPluginRegistrant;

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import '../storage/secure_key_value_store.dart';
import 'builtin_poller.dart';
import 'builtin_store.dart';
import 'instant_listener.dart';
import 'push_plugins.dart';

const _service = MethodChannel('dongino/instant_push_service');

@pragma('vm:entry-point')
void instantPushMain() {
  WidgetsFlutterBinding.ensureInitialized();
  DartPluginRegistrant.ensureInitialized();
  unawaited(_run());
}

Future<void> _run() async {
  const store = BuiltInPushStore(FlutterSecureKeyValueStore());
  final poller = BuiltInPoller(store, LocalPushNotifications());
  final listener = InstantListener(store, poller.poll);
  listenToService(listener.retryNow);
  await listener.run();
  try {
    await _service.invokeMethod<void>('done');
  } on Object {
    // The service is already gone.
  }
}

/// Calls [onNetwork] when the service says that there is a network again.
void listenToService(void Function() onNetwork) {
  _service.setMethodCallHandler((call) async {
    if (call.method == 'network') onNetwork();
  });
}
