import 'package:chat_kit/chat_kit.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/chat/chat_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/chat.dart';
import '../helpers/fakes.dart';

/// A socket that never connects: these tests are about the outbox.
class _NoSocket implements ChatSocketFactory {
  @override
  Future<ChatSocket> open() => Future<ChatSocket>.error(StateError('offline'));
}

Future<void> _until(bool Function() done) async {
  for (var i = 0; i < 150 && !done(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 20));
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late MemoryChatStore store;
  late FakeAdapter adapter;
  late ProviderContainer container;

  bool isSend(RecordedRequest r) =>
      r.method == 'POST' && r.path == '/v1/groups/g1/chats/event/e1/messages';

  Future<void> signIn() async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    adapter = FakeAdapter((r) {
      if (r.path == '/v1/auth/refresh') {
        return jsonBody(200, {'tokens': tokensJson()});
      }
      if (r.authorization == null) return errorBody(401, 'unauthenticated');
      if (isSend(r)) {
        return jsonBody(
          201,
          chatMessageJson(
            id: 'sent1',
            seq: 2,
            clientMsgId: 'queued-1',
            sender: chatSenderJson(id: chatMeId, name: 'علی'),
            body: 'queued text',
          ),
        );
      }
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
        chatSocketFactoryProvider.overrideWithValue(_NoSocket()),
      ],
    );
    container.listen(authControllerProvider, (_, _) {});
    await _until(() => container.read(authControllerProvider).user != null);
    expect(container.read(authControllerProvider).user, isNotNull);
    // The session exists once someone reads it (the app shell does).
    container.listen(chatSessionProvider, (_, _) {});
    expect(container.read(chatSessionProvider), isNotNull);
  }

  setUp(() => store = MemoryChatStore());

  test('queued sends of the last run go out after sign-in, no screen needed',
      () async {
    await store.apply(
      chatRef,
      ChatStoreBatch()
        ..putOutbox.add(
          OutboxEntry(
            clientMsgId: 'queued-1',
            body: 'queued text',
            createdAt: DateTime.utc(2026, 12, 5),
          ),
        ),
    );
    await signIn();
    await _until(() => adapter.requests.any(isSend));
    expect(adapter.requests.where(isSend), hasLength(1));
    final body = adapter.requests.firstWhere(isSend).body;
    expect('$body', contains('queued-1'));
    // Reconciled: the entry left the outbox, and the resumer let go.
    await _until(() => store.debugOutboxIsEmpty(chatRef));
    expect(await store.outbox(chatRef), isEmpty);
    expect(await store.conversationsWithOutbox(), isEmpty);
  });

  test('with nothing queued nothing is sent and no chat is opened', () async {
    await signIn();
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(adapter.requests.where(isSend), isEmpty);
    expect(adapter.requests.where((r) => r.path.contains('/chats/')), isEmpty);
  });

  test('opening the chat while it resumes does not send twice', () async {
    await store.apply(
      chatRef,
      ChatStoreBatch()
        ..putOutbox.add(
          OutboxEntry(
            clientMsgId: 'queued-1',
            body: 'queued text',
            createdAt: DateTime.utc(2026, 12, 5),
          ),
        ),
    );
    await signIn();
    final sub = container.listen(chatControllerProvider(chatRef), (_, _) {});
    addTearDown(sub.close);
    await _until(() => adapter.requests.any(isSend));
    await Future<void>.delayed(const Duration(milliseconds: 200));
    expect(adapter.requests.where(isSend), hasLength(1));
  });
}

extension on MemoryChatStore {
  bool debugOutboxIsEmpty(ConversationRef ref) =>
      debugDump(ref).contains('queued text') == false;
}
