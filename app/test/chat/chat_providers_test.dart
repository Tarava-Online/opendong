import 'package:chat_kit/chat_kit.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/chat/chat_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/chat.dart';
import '../helpers/fakes.dart';

/// Counts how often it was wiped.
class _SpyStore extends MemoryChatStore {
  int wipes = 0;

  @override
  Future<void> wipeAll() {
    wipes++;
    return super.wipeAll();
  }
}

/// A socket that never connects: these tests are about the session.
class _NoSocket implements ChatSocketFactory {
  int attempts = 0;

  @override
  Future<ChatSocket> open() {
    attempts++;
    return Future<ChatSocket>.error(StateError('offline'));
  }
}

Future<void> _settle() => Future<void>.delayed(const Duration(milliseconds: 30));

/// Waits (real time) until [done] holds.
Future<void> _until(bool Function() done) async {
  for (var i = 0; i < 100 && !done(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 20));
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late MemoryKeyValueStore kv;
  late FakeAdapter adapter;
  late _SpyStore store;
  late _NoSocket socket;
  late ProviderContainer container;

  AuthController auth() => container.read(authControllerProvider.notifier);

  setUp(() async {
    kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    store = _SpyStore();
    socket = _NoSocket();
    adapter = FakeAdapter((r) {
      if (r.path == '/v1/auth/refresh') {
        return jsonBody(200, {'tokens': tokensJson()});
      }
      if (r.authorization == null) return errorBody(401, 'unauthenticated');
      return switch (r.path) {
        '/v1/me' => jsonBody(200, meJson()),
        '/v1/groups/g1/chats/event/e1' => jsonBody(200, chatStateJson()),
        '/v1/groups/g1/chats/event/e1/messages' => jsonBody(
          200,
          chatPageJson([chatMessageJson()]),
        ),
        '/v1/groups/g1/chats/event/e1/members' => jsonBody(
          200,
          chatMembersJson(),
        ),
        '/v1/groups/g1/chats/event/e1/changes' => jsonBody(
          200,
          chatChangesJson(),
        ),
        _ => jsonBody(204, null),
      };
    });
    container = ProviderContainer.test(
      overrides: [
        ...fakeBackendOverrides(adapter, kv: kv),
        chatStoreProvider.overrideWithValue(store),
        chatSocketFactoryProvider.overrideWithValue(socket),
      ],
    );
    container.listen(authControllerProvider, (_, _) {});
    // Bootstrap: signed in from the stored refresh token, profile loaded.
    await _until(() => container.read(authControllerProvider).user != null);
    expect(container.read(authControllerProvider).user, isNotNull);
  });

  ChatSession? session() => container.read(chatSessionProvider);

  test('there is one session per signed in user, with that user id', () {
    final first = session()!;
    expect(first.userId, chatMeId);
    expect(first.auth.userId, chatMeId);
    expect(identical(session(), first), isTrue);
  });

  test('nothing exists while signed out', () async {
    await auth().logout();
    expect(session(), isNull);
    expect(container.read(chatControllerProvider(chatRef)), isNull);
  });

  test('one controller per conversation, shared while watched', () async {
    final sub = container.listen(chatControllerProvider(chatRef), (_, _) {});
    addTearDown(sub.close);
    final a = sub.read()!;
    expect(identical(container.read(chatControllerProvider(chatRef)), a),
        isTrue);
    expect(a.ref.kind, 'event');
    expect(a.ref.subjectId, 'e1');
    await _until(() => a.phase == ChatPhase.ready);
    expect(a.phase, ChatPhase.ready);
    expect(a.messages.single.body, 'سلام');
    final other = container.read(
      chatControllerProvider(
        const ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 'e2'),
      ),
    );
    expect(identical(other, a), isFalse);
  });

  Future<ChatSession> openChatThenEnd(Future<void> Function() end) async {
    final sub = container.listen(chatControllerProvider(chatRef), (_, _) {});
    addTearDown(sub.close);
    final chat = sub.read()!;
    await _until(() => chat.phase == ChatPhase.ready);
    expect(chat.phase, ChatPhase.ready);
    final before = session()!;
    final wipesBefore = store.wipes;
    var ended = 0;
    ChatConnectionState? socketAtEnd;
    final listener = before.auth.sessionEnded.listen((_) {
      ended++;
      // The socket manager listens first and ends itself.
      socketAtEnd = before.sockets.state;
    });
    await end();
    await _settle();
    await listener.cancel();
    expect(ended, 1, reason: 'the controllers were told the session is over');
    expect(socketAtEnd, ChatConnectionState.ended);
    expect(store.wipes, greaterThan(wipesBefore), reason: 'store wiped');
    // The manager was disposed with the session.
    expect(() => before.sockets.addListener(() {}), throwsA(anything));
    expect(session(), isNull);
    expect(container.read(chatControllerProvider(chatRef)), isNull);
    return before;
  }

  test('logout tears everything down and wipes the store', () async {
    await openChatThenEnd(() => auth().logout());
  });

  test('session expiry or revocation does the same', () async {
    await openChatThenEnd(() async => auth().sessionExpired());
  });

  test('account deletion does the same', () async {
    await openChatThenEnd(() => auth().deleteAccount(password: 'pw'));
    expect(adapter.requests.any((r) => r.path == '/v1/me/delete'), isTrue);
  });

  test('no request carries a token in its URL', () async {
    final sub = container.listen(chatControllerProvider(chatRef), (_, _) {});
    addTearDown(sub.close);
    await _settle();
    expect(adapter.requests.where((r) => r.path.contains('/chats/')), isNotEmpty);
    for (final r in adapter.requests) {
      expect(r.uri.toString(), isNot(contains('odr1_')));
      expect(r.uri.toString(), isNot(contains('access-')));
    }
  });
}
