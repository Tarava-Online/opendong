import 'dart:io';

import 'package:chat_kit/chat_kit.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/chat/chat_providers.dart';
import 'package:dongino/chat/store/encrypted_chat_store.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/chat.dart';
import '../helpers/fakes.dart';
import 'store/support.dart';

/// The encrypted store belongs to one user, and nothing of a user may be
/// readable, or sent, after a different user (or nobody) is signed in.
class _NoSocket implements ChatSocketFactory {
  @override
  Future<ChatSocket> open() => Future<ChatSocket>.error(StateError('offline'));
}

Future<void> _until(bool Function() done) async {
  for (var i = 0; i < 150 && !done(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 20));
  }
}

List<String> _chatFiles(TempDir t) => [
      for (final e in t.dir.listSync())
        if (e is File) e.uri.pathSegments.last
    ];

/// What a previous run of user A left: an encrypted database with a queued
/// send, its key, and nothing else (no wipe ran).
Future<void> _leaveUserAsFiles(TempDir tmp, MemoryKeyValueStore kv) async {
  final a = EncryptedChatStore(
    userId: 'previous-user-a',
    directory: () async => tmp.dir,
    keys: kv,
  );
  await a.apply(
    chatRef,
    ChatStoreBatch()
      ..putOutbox.add(OutboxEntry(
          clientMsgId: 'queued-by-a',
          body: 'A-OUTBOX-TEXT',
          createdAt: DateTime.utc(2026, 12, 5)))
      ..putMessages.add(ChatMessage(
        id: 'ma',
        seq: 1,
        rev: 1,
        clientMsgId: 'c-ma',
        sender: const ChatSender(userId: 'previous-user-a', name: 'A'),
        body: 'A-MESSAGE-TEXT',
        createdAt: DateTime.utc(2026, 12, 5),
      )),
  );
  await a.close();
  expect(_chatFiles(tmp), isNotEmpty);
  expect(kv.data.keys.where((k) => k.startsWith('chat_db_key')), isNotEmpty);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late TempDir tmp;
  late ProviderContainer container;

  setUp(() => tmp = TempDir());
  tearDown(() {
    container.dispose();
    tmp.dispose();
  });

  FakeAdapter backend({bool meFails = false}) => FakeAdapter((r) {
        if (r.path == '/v1/auth/refresh') {
          return jsonBody(200, {'tokens': tokensJson()});
        }
        if (r.authorization == null) return errorBody(401, 'unauthenticated');
        return switch (r.path) {
          '/v1/me' =>
            meFails ? errorBody(503, 'unavailable') : jsonBody(200, meJson()),
          '/v1/groups/g1/chats/event/e1' => jsonBody(200, chatStateJson()),
          '/v1/groups/g1/chats/event/e1/messages' =>
            r.method == 'POST'
                ? jsonBody(201, chatMessageJson(id: 'sent'))
                : jsonBody(200, chatPageJson([chatMessageJson()])),
          '/v1/groups/g1/chats/event/e1/members' =>
            jsonBody(200, chatMembersJson()),
          '/v1/groups/g1/chats/event/e1/changes' =>
            jsonBody(200, chatChangesJson()),
          _ => jsonBody(204, null),
        };
      });

  ProviderContainer makeContainer(FakeAdapter adapter, MemoryKeyValueStore kv) =>
      container = ProviderContainer.test(
        overrides: [
          ...fakeBackendOverrides(adapter, kv: kv),
          chatStoreDirectoryProvider.overrideWithValue(() async => tmp.dir),
          chatSocketFactoryProvider.overrideWithValue(_NoSocket()),
        ],
      );

  test(
      'sign in as B over the leftovers of A: B sees nothing, sends nothing of '
      "A's outbox, and A's files and key are gone", () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    await _leaveUserAsFiles(tmp, kv);
    final adapter = backend();
    makeContainer(adapter, kv);
    container.listen(authControllerProvider, (_, _) {});
    await _until(() => container.read(authControllerProvider).user != null);
    expect(container.read(authControllerProvider).user!.id, chatMeId);

    // The session of B resumes the outbox: there is nothing to resume.
    final session = container.read(chatSessionProvider)!;
    expect(await session.store.conversationsWithOutbox(), isEmpty);
    expect(await session.store.outbox(chatRef), isEmpty);
    expect(await session.store.messages(chatRef, limit: 10), isEmpty);
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(
      adapter.requests.where((r) => r.method == 'POST' && r.path.contains('/messages')),
      isEmpty,
      reason: "nothing of A's outbox is sent as B",
    );
    expect(adapter.requests.any((r) => '${r.body}'.contains('A-OUTBOX-TEXT')),
        isFalse);

    // Only B's own file and key exist.
    final files = _chatFiles(tmp);
    expect(files.every((f) => f.startsWith('chat-')), isTrue);
    expect(files.every((f) => f.contains(EncryptedChatStore.tagFor(chatMeId))),
        isTrue,
        reason: 'no file of another user is left: $files');
    expect(kv.data.keys.where((k) => k.startsWith('chat_db_key')),
        [EncryptedChatStore.keyNameFor(chatMeId)]);
  });

  test('a cold start whose session is rejected leaves no chat file or key',
      () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    await _leaveUserAsFiles(tmp, kv);
    // The profile cannot be loaded: signed in without a user, so no chat
    // session (and no chat store) is ever built.
    makeContainer(backend(meFails: true), kv);
    container.listen(authControllerProvider, (_, _) {});
    await _until(() => container.read(authControllerProvider).profileFailed);
    expect(container.read(authControllerProvider).user, isNull);
    expect(container.read(chatSessionProvider), isNull);

    await container.read(authControllerProvider.notifier).sessionExpired();

    expect(container.read(authControllerProvider).status, AuthStatus.signedOut);
    expect(_chatFiles(tmp), isEmpty);
    expect(kv.data.keys.where((k) => k.startsWith('chat_db_key')), isEmpty);
  });

  test('starting signed out removes what a killed session left', () async {
    final kv = MemoryKeyValueStore();
    await _leaveUserAsFiles(tmp, kv);
    kv.data['device_id'] = 'keep-me';
    makeContainer(backend(), kv);
    container.listen(authControllerProvider, (_, _) {});
    await _until(() =>
        container.read(authControllerProvider).status == AuthStatus.signedOut &&
        _chatFiles(tmp).isEmpty);
    expect(container.read(authControllerProvider).status, AuthStatus.signedOut);
    expect(_chatFiles(tmp), isEmpty);
    expect(kv.data.keys.where((k) => k.startsWith('chat_db_key')), isEmpty);
    expect(kv.data['device_id'], 'keep-me');
  });

  test('logout leaves no chat file or key either', () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    makeContainer(backend(), kv);
    container.listen(authControllerProvider, (_, _) {});
    await _until(() => container.read(authControllerProvider).user != null);
    final session = container.read(chatSessionProvider)!;
    await session.store.apply(
        chatRef,
        ChatStoreBatch()
          ..putOutbox.add(OutboxEntry(
              clientMsgId: 'o', body: 'x', createdAt: DateTime.utc(2026))));
    expect(_chatFiles(tmp), isNotEmpty);

    await container.read(authControllerProvider.notifier).logout();

    expect(_chatFiles(tmp), isEmpty);
    expect(kv.data.keys.where((k) => k.startsWith('chat_db_key')), isEmpty);
  });
}
