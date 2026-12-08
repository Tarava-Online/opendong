/// Receiving a push, also when the app was not running.
///
/// ADR-0008: this path makes no authenticated request and does not touch the
/// tokens (a second refresh of the rotating refresh token could revoke the
/// session). Keep the API client and the session out of its imports; a test
/// checks that.
library;

import 'dart:typed_data';

import '../storage/secure_key_value_store.dart';
import 'builtin_distributor.dart';
import 'builtin_job.dart';
import 'builtin_poller.dart';
import 'builtin_store.dart';
import 'push_message.dart';
import 'push_platform.dart';
import 'push_plugins.dart';

/// The argument `main` gets when the UnifiedPush plugin starts the app without
/// a screen to deliver a message.
const pushBackgroundArgument = '--unifiedpush-bg';

bool isPushBackgroundStart(List<String> args) =>
    args.contains(pushBackgroundArgument);

/// Shows the generic notification for a valid message; ignores everything else.
Future<void> handlePushMessage(
  Uint8List content, {
  required bool decrypted,
  required PushNotifications notifications,
}) async {
  if (!decrypted) return;
  final notice = PushNotice.parse(content);
  if (notice == null) return;
  try {
    await notifications.show(notice.toPayload());
  } on Object {
    // Delivery is best effort.
  }
}

PushPlatform createPushPlatform() {
  final notifications = LocalPushNotifications();
  const store = BuiltInPushStore(FlutterSecureKeyValueStore());
  return PushPlatform(
    notifications: notifications,
    distributor: CombinedDistributor(
      apps: UnifiedPushDistributor(
        (content, decrypted) => handlePushMessage(
          content,
          decrypted: decrypted,
          notifications: notifications,
        ),
      ),
      store: store,
      poller: BuiltInPoller(store, notifications),
      scheduler: const WorkmanagerScheduler(),
    ),
  );
}
