/// Opens the group of a tapped notification.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_providers.dart';
import '../groups/group_providers.dart';
import '../router/app_router.dart';
import 'push_message.dart';
import 'push_platform.dart';

/// The tapped notification that has not been opened yet.
class PushTapController extends Notifier<PushNotice?> {
  @override
  PushNotice? build() => null;

  void tapped(String? payload) {
    final notice = PushNotice.fromPayload(payload);
    if (notice != null) state = notice;
  }

  void done() => state = null;
}

final pushTapProvider = NotifierProvider<PushTapController, PushNotice?>(
  PushTapController.new,
);

/// Waits until the app can show the group: signed in, past the profile and
/// email gates, groups loaded. A signed-out app drops the tap, and the normal
/// login flow follows.
final pushOpenerProvider = Provider<void>((ref) {
  final platform = ref.watch(pushPlatformProvider);
  if (platform == null) return;

  void open() {
    if (!ref.mounted) return;
    final notice = ref.read(pushTapProvider);
    if (notice == null) return;
    final auth = ref.read(authControllerProvider);
    if (auth.status == AuthStatus.signedOut) {
      ref.read(pushTapProvider.notifier).done();
      return;
    }
    if (auth.status != AuthStatus.signedIn ||
        auth.needsProfile ||
        auth.needsEmail) {
      return;
    }
    final groups = ref.read(groupsControllerProvider).groups;
    if (groups == null) return;
    ref.read(pushTapProvider.notifier).done();
    final known = groups
        .where((g) => g.id.toLowerCase() == notice.groupId)
        .firstOrNull;
    if (known != null) {
      unawaited(ref.read(groupsControllerProvider.notifier).select(known.id));
    }
    final router = ref.read(appRouterProvider);
    router.go(
      known != null && notice.kind.isTransfer
          ? AppRoutes.settlement
          : AppRoutes.events,
    );
    if (known == null) return;
    // On top of the events, so that back leads there. Whether the user may
    // see the event is the screen's usual question to the server.
    switch (notice.kind) {
      case PushKind.chatMessage:
        unawaited(router.push(AppRoutes.eventChat(notice.id)));
      case PushKind.eventFiles:
        unawaited(router.push(AppRoutes.eventFiles(notice.id), extra: known.id));
      // The group screen holds the requests and the people paid for.
      case PushKind.bearerRequest ||
          PushKind.bearerAccepted ||
          PushKind.bearerEnded ||
          PushKind.bearerAdded:
        unawaited(router.push(AppRoutes.group));
      case PushKind.eventFinalized ||
          PushKind.transferPending ||
          PushKind.transferConfirmed ||
          PushKind.transferRejected:
        break;
    }
  }

  // After the change that woke us up has reached everyone, the router first.
  void schedule() => scheduleMicrotask(open);

  ref.listen(pushTapProvider, (_, _) => schedule());
  ref.listen(
    authControllerProvider.select(
      (auth) => (auth.status, auth.needsProfile, auth.needsEmail),
    ),
    (_, _) => schedule(),
  );
  ref.listen(
    groupsControllerProvider.select((state) => state.groups),
    (_, _) => schedule(),
  );

  void tapped(String? payload) {
    if (ref.mounted) ref.read(pushTapProvider.notifier).tapped(payload);
  }

  unawaited(
    platform.notifications
        .listen(tapped)
        .then(tapped)
        .catchError((Object _) {}),
  );
});
