import 'dart:async';

import 'package:chat_kit/chat_kit.dart';
import 'package:flutter/foundation.dart' show mapEquals;
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_providers.dart';
import '../config/app_config.dart';
import '../core/foreground_tick.dart';
import '../groups/group_providers.dart';
import 'chat_auth.dart';
import 'chat_socket.dart';
import 'chat_transport.dart';
import 'store/chat_store_directory.dart';
import 'store/encrypted_chat_store.dart';

export 'store/chat_store_directory.dart' show chatStoreDirectoryProvider;

/// THE seam for the local cache and outbox: the encrypted SQLite store (ADR-0010,
/// "Local store and erasure"). One instance per signed-in user, bound to that
/// user (its file and key are named from a hash of the user id), opened lazily
/// on first use, closed when the user changes or signs out. Opening first
/// removes whatever another user, or nobody, left on disk. The session provider
/// wipes it (files and key) whenever the signed-in session goes away, and the
/// auth controller clears what is left when nobody is signed in. Tests override
/// this with `MemoryChatStore`.
final chatStoreProvider = Provider<ChatStore>((ref) {
  // Rebuilt (and the old one closed) when the signed-in user changes.
  final userId = ref.watch(
    authControllerProvider.select(
      (auth) => auth.status == AuthStatus.signedIn ? auth.user?.id : null,
    ),
  );
  // Nobody signed in: nothing may be written, and nothing uses this.
  if (userId == null) return MemoryChatStore();
  final store = EncryptedChatStore(
    userId: userId,
    directory: ref.watch(chatStoreDirectoryProvider),
    keys: ref.watch(secureKeyValueStoreProvider),
  );
  ref.onDispose(() => unawaited(store.close().catchError((Object _) {})));
  return store;
});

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

  // Resume the queued sends of the last run (the outbox survives a restart).
  final resume = _OutboxResumer(ref.container, store);
  unawaited(resume.start());

  ref.onDispose(() {
    WidgetsBinding.instance.removeObserver(lifecycle);
    resume.dispose();
    // Controllers listen to this and wipe; the store is wiped here as well so
    // that nothing depends on a screen being open.
    auth.end();
    sockets.dispose();
    unawaited(store.wipeAll().catchError((Object _) {}));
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

/// After sign-in, opens the controller of every conversation that still has
/// queued sends, so they go out without the user opening that chat. It uses the
/// same autoDispose provider as the screens (one controller per conversation,
/// so nothing is sent twice) and lets go of a controller once its outbox is
/// empty, or the conversation is lost or over.
class _OutboxResumer {
  _OutboxResumer(this._container, this._store);

  final ProviderContainer _container;
  final ChatStore _store;
  final List<void Function()> _releases = [];
  bool _disposed = false;

  Future<void> start() async {
    final List<ConversationRef> pending;
    try {
      pending = await _store.conversationsWithOutbox();
    } catch (_) {
      return; // no store, no resume; the chat itself reports its own errors
    }
    if (_disposed) return;
    for (final conversation in pending) {
      final sub = _container.listen<ChatController?>(
        chatControllerProvider(conversation),
        (_, _) {},
      );
      final controller = sub.read();
      if (controller == null) {
        sub.close();
        continue;
      }
      late void Function() release;
      var released = false;
      void check() {
        final done =
            controller.phase == ChatPhase.lostAccess ||
            controller.phase == ChatPhase.ended ||
            (controller.phase == ChatPhase.ready && controller.outbox.isEmpty);
        if (done) release();
      }

      release = () {
        if (released) return;
        released = true;
        controller.removeListener(check);
        _releases.remove(release);
        sub.close();
      };
      _releases.add(release);
      controller.addListener(check);
      check();
    }
  }

  void dispose() {
    _disposed = true;
    for (final release in [..._releases]) {
      release();
    }
  }
}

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
      final container = ref.container;
      ref.onDispose(() {
        // What was just read is sent first, then the badges are counted again.
        final flushed = controller.flushRead();
        controller.dispose();
        unawaited(
          flushed.whenComplete(() {
            try {
              if (container.read(chatUnreadProvider.exists)) {
                unawaited(container.read(chatUnreadProvider.notifier).refresh());
              }
            } on StateError {
              // The app is closing.
            }
          }),
        );
      });
      unawaited(controller.open().catchError((Object _) {}));
      return controller;
    });

/// The chat of an event of [groupId].
ConversationRef eventConversation(String groupId, String eventId) =>
    ConversationRef(tenantId: groupId, kind: 'event', subjectId: eventId);

/// Unread messages per event of the current group, only events that have any.
/// Counted by the server: own, deleted and hidden messages do not count.
final chatUnreadProvider =
    NotifierProvider<ChatUnreadController, Map<String, int>>(
      ChatUnreadController.new,
    );

class ChatUnreadController extends Notifier<Map<String, int>> {
  /// Changes with account, group and refresh: older answers are dropped.
  int _epoch = 0;
  String? _groupId;

  @override
  Map<String, int> build() {
    // Another account never sees what this one fetched.
    ref.watch(authControllerProvider.select((auth) => auth.user?.id));
    _groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
    _epoch++;
    ref.listen(foregroundTickProvider, (_, _) => unawaited(refresh()));
    if (_groupId != null) Future.microtask(refresh);
    return const {};
  }

  /// A failure keeps what is shown: the badge is a hint, not worth an error.
  Future<void> refresh() async {
    if (!ref.mounted) return;
    final groupId = _groupId;
    if (groupId == null) return;
    final epoch = ++_epoch;
    Map<String, int> next;
    try {
      final chats = await ref.read(chatTransportProvider).summaries(groupId);
      next = {
        for (final chat in chats)
          if (chat.kind == 'event' && chat.unread > 0)
            chat.subjectId: chat.unread,
      };
    } on ChatFailure catch (e) {
      // No longer in the group, or a server without chat.
      if (!e.isNotFound) return;
      next = const {};
    }
    if (!ref.mounted || epoch != _epoch || mapEquals(next, state)) return;
    state = next;
  }
}
