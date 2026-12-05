import 'dart:async';

import 'package:chat_kit/chat_kit.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_providers.dart';
import '../config/app_config.dart';
import 'chat_auth.dart';
import 'chat_socket.dart';
import 'chat_transport.dart';

/// THE seam for the local cache and outbox. Phase 1 keeps everything in memory
/// (nothing is written to disk and nothing survives a restart); E8-5c replaces
/// this one provider with the encrypted store. The session provider wipes it
/// whenever the signed-in session goes away.
final chatStoreProvider = Provider<ChatStore>((ref) => MemoryChatStore());

/// Called when a tombstone or a hide removes a message (images, phase 2).
final chatCacheEvictorProvider = Provider<ChatCacheEvictor>(
  (ref) => const NoopChatCacheEvictor(),
);

/// Opens the WebSocket on the app's server (`wss`, no credential in the URL).
final chatSocketFactoryProvider = Provider<ChatSocketFactory>(
  (ref) => chatSocketFactoryFor(AppConfig.apiBaseUrl),
);

final chatTransportProvider = Provider<ChatTransport>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return DioChatTransport(ref.watch(dioProvider));
});

/// What one signed-in session owns: the shared socket, the auth bridge, and
/// the store that is wiped when it ends.
class ChatSession {
  ChatSession({
    required this.userId,
    required this.auth,
    required this.transport,
    required this.sockets,
    required this.store,
    required this.evictor,
  });

  final String userId;
  final AppChatAuth auth;
  final ChatTransport transport;
  final ChatSocketManager sockets;
  final ChatStore store;
  final ChatCacheEvictor evictor;
}

/// Null unless signed in with a loaded profile. It is rebuilt (the old session
/// torn down, the store wiped) when the status leaves `signedIn` or the user id
/// changes: logout, session expiry or revocation, account deletion and
/// switching accounts all end up there, so none of those paths is changed.
final chatSessionProvider = Provider<ChatSession?>((ref) {
  final userId = ref.watch(
    authControllerProvider.select(
      (auth) => auth.status == AuthStatus.signedIn ? auth.user?.id : null,
    ),
  );
  if (userId == null) return null;

  final transport = ref.watch(chatTransportProvider);
  final store = ref.watch(chatStoreProvider);
  final auth = AppChatAuth(
    userId: userId,
    // Refreshes the tokens through the interceptor, or expires the session.
    probe: () => ref.read(authApiProvider).me().then((_) {}),
  );
  final sockets = ChatSocketManager(
    transport: transport,
    factory: ref.watch(chatSocketFactoryProvider),
    auth: auth,
  );
  final lifecycle = _Foreground(sockets);
  WidgetsBinding.instance.addObserver(lifecycle);
  sockets.setForeground(lifecycle.isForeground);

  ref.onDispose(() {
    WidgetsBinding.instance.removeObserver(lifecycle);
    // Controllers listen to this and wipe; the store is wiped here as well so
    // that nothing depends on a screen being open.
    auth.end();
    sockets.dispose();
    unawaited(store.wipeAll());
  });

  return ChatSession(
    userId: userId,
    auth: auth,
    transport: transport,
    sockets: sockets,
    store: store,
    evictor: ref.watch(chatCacheEvictorProvider),
  );
});

/// The socket is open only while the app is in the foreground.
class _Foreground with WidgetsBindingObserver {
  _Foreground(this._sockets);

  final ChatSocketManager _sockets;

  bool get isForeground {
    final s = WidgetsBinding.instance.lifecycleState;
    return s == null || s == AppLifecycleState.resumed;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _sockets.setForeground(state == AppLifecycleState.resumed);
  }
}

/// One controller per conversation, alive while something watches it. Null
/// when nobody is signed in. [ConversationRef.tenantId] is the group id.
final chatControllerProvider = Provider.autoDispose
    .family<ChatController?, ConversationRef>((ref, conversation) {
      final session = ref.watch(chatSessionProvider);
      if (session == null) return null;
      final controller = ChatController(
        ref: conversation,
        transport: session.transport,
        store: session.store,
        auth: session.auth,
        sockets: session.sockets,
        evictor: session.evictor,
      );
      ref.onDispose(controller.dispose);
      unawaited(controller.open().catchError((Object _) {}));
      return controller;
    });

/// The chat of an event of [groupId].
ConversationRef eventConversation(String groupId, String eventId) =>
    ConversationRef(tenantId: groupId, kind: 'event', subjectId: eventId);
