import 'package:chat_kit/chat_kit.dart';
import 'package:chat_kit/testing.dart';
import 'package:dongino/chat/store/encrypted_chat_store.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:sqlite3/sqlite3.dart';

import '../../helpers/fakes.dart';
import 'support.dart';

const ref = ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 's1');

OutboxEntry entry(String id, {String body = 'queued text'}) =>
    OutboxEntry(clientMsgId: id, body: body, createdAt: DateTime.utc(2026));

ChatMessage msg(String id, int seq, {String body = 'hello'}) => ChatMessage(
      id: id,
      seq: seq,
      rev: 1,
      clientMsgId: 'c-$id',
      sender: const ChatSender(userId: 'u1', name: 'Sara'),
      body: body,
      createdAt: DateTime.utc(2026, 12, 4, 10, seq),
    );

void main() {
  late TempDir tmp;
  late MemoryKeyValueStore keys;
  final opened = <EncryptedChatStore>[];

  setUp(() {
    tmp = TempDir();
    keys = MemoryKeyValueStore();
  });
  tearDown(() async {
    for (final s in opened) {
      await s.close();
    }
    opened.clear();
    tmp.dispose();
  });

  EncryptedChatStore open({
    List<ChatStoreMigration>? migrations,
    List<String>? events,
    Duration retry = const Duration(seconds: 5),
  }) {
    final s = makeStore(tmp, keys,
        migrations: migrations, events: events, checkpointRetry: retry);
    opened.add(s);
    return s;
  }

  // The contract suite: a fresh directory and key store per create(), the
  // same files and key after a "restart".
  group('contract', () {
    late TempDir contractTmp;
    late MemoryKeyValueStore contractKeys;
    final stores = <EncryptedChatStore>[];

    EncryptedChatStore make() {
      final s = makeStore(contractTmp, contractKeys);
      stores.add(s);
      return s;
    }

    setUp(() {
      contractTmp = TempDir();
      contractKeys = MemoryKeyValueStore();
    });
    tearDown(() async {
      for (final s in stores) {
        await s.close();
      }
      stores.clear();
      contractTmp.dispose();
    });

    chatStoreContractTests(
      () async => make(),
      reopen: (previous) async {
        await (previous as EncryptedChatStore).close();
        return make();
      },
    );
  });

  test('the key is 256 random bits kept under its own name, made on first open',
      () async {
    final s = open();
    expect(keys.data, isEmpty);
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    final k = keys.data[EncryptedChatStore.defaultKeyName]!;
    expect(RegExp(r'^[0-9a-f]{64}$').hasMatch(k), isTrue);
    expect(keys.data.length, 1);
    // A second store gets a different key.
    final other = TempDir();
    final keys2 = MemoryKeyValueStore();
    final s2 = makeStore(other, keys2);
    await s2.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    expect(keys2.data[EncryptedChatStore.defaultKeyName], isNot(k));
    await s2.close();
    other.dispose();
  });

  test('the file on disk is encrypted and never plain SQLite', () async {
    final s = open();
    await s.apply(
        ref, ChatStoreBatch()..putMessages.add(msg('a', 1, body: 'MARK-A-123')));
    await s.close();
    final bytes = dbFile(tmp).readAsBytesSync();
    expect(containsBytes(bytes, 'SQLite format 3'), isFalse);
    expect(containsBytes(bytes, 'MARK-A-123'), isFalse);
  });

  test('a restart keeps the outbox and conversationsWithOutbox', () async {
    var s = open();
    await s.apply(ref, ChatStoreBatch()..putOutbox.addAll([entry('1'), entry('2')]));
    await s.close();
    s = open();
    expect((await s.outbox(ref)).map((e) => e.clientMsgId), ['1', '2']);
    expect(await s.conversationsWithOutbox(), [ref]);
  });

  test('a wrong key deletes the file and starts empty, the old text is gone',
      () async {
    var s = open();
    await s.apply(
        ref,
        ChatStoreBatch()
          ..putMessages.add(msg('a', 1))
          ..putOutbox.add(entry('1')));
    await s.close();
    keys.data[EncryptedChatStore.defaultKeyName] = 'ab' * 32;
    final events = <String>[];
    s = open(events: events);
    expect(await s.messages(ref, limit: 5), isEmpty);
    expect(await s.outbox(ref), isEmpty);
    expect(events, contains('unreadable_reset'));
    // The new file works and is keyed with the key now in the store.
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('b', 2)));
    expect((await s.messages(ref, limit: 5)).single.id, 'b');
  });

  test('a missing key deletes the file and starts empty', () async {
    var s = open();
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    await s.close();
    final oldKey = keys.data[EncryptedChatStore.defaultKeyName]!;
    keys.data.remove(EncryptedChatStore.defaultKeyName);
    final events = <String>[];
    s = open(events: events);
    expect(await s.messages(ref, limit: 5), isEmpty);
    expect(events, contains('key_missing_reset'));
    final newKey = keys.data[EncryptedChatStore.defaultKeyName]!;
    expect(newKey, isNot(oldKey));
  });

  test('an unencrypted file is refused: never read, replaced by an encrypted one',
      () async {
    // A key exists (the normal case), the file on disk is plain SQLite.
    keys.data[EncryptedChatStore.defaultKeyName] = '12' * 32;
    final plain = sqlite3.open(dbFile(tmp).path);
    plain.execute('CREATE TABLE msg(json TEXT)');
    plain.execute("INSERT INTO msg VALUES ('PLAINTEXT-MARKER-QQ')");
    plain.close();
    expect(containsBytes(dbFile(tmp).readAsBytesSync(), 'PLAINTEXT-MARKER-QQ'),
        isTrue);
    final events = <String>[];
    final s = open(events: events);
    expect(await s.messages(ref, limit: 5), isEmpty);
    expect(events, contains('unreadable_reset'));
    await s.close();
    final bytes = dbFile(tmp).readAsBytesSync();
    expect(containsBytes(bytes, 'PLAINTEXT-MARKER-QQ'), isFalse);
    expect(containsBytes(bytes, 'SQLite format 3'), isFalse);
  });

  test('a newer schema than this build knows is reset, not read', () async {
    var s = open();
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    await s.close();
    final raw = openKeyed(
        dbFile(tmp).path, keys.data[EncryptedChatStore.defaultKeyName]!);
    raw.userVersion = 99; // a build from the future wrote this file
    raw.close();
    final events = <String>[];
    s = open(events: events);
    expect(await s.messages(ref, limit: 5), isEmpty);
    expect(events, contains('unreadable_reset'));
  });

  test('user_version is set and migrations run once, keeping data', () async {
    var s = open();
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    await s.close();
    var raw = openKeyed(
        dbFile(tmp).path, keys.data[EncryptedChatStore.defaultKeyName]!);
    expect(raw.userVersion, 1);
    raw.close();

    var ran = 0;
    // Real v1 is not exported: build the next step on top of the shipped
    // schema by listing a no-op v1 first (existing files are at version 1).
    s = open(migrations: [
      (db) => throw StateError('v1 must not run again'),
      (db) {
        ran++;
        db.execute('CREATE TABLE extra(x INTEGER)');
      },
    ]);
    expect((await s.messages(ref, limit: 5)).single.id, 'a');
    expect(ran, 1);
    await s.close();
    raw = openKeyed(
        dbFile(tmp).path, keys.data[EncryptedChatStore.defaultKeyName]!);
    expect(raw.userVersion, 2);
    expect(raw.select("SELECT name FROM sqlite_master WHERE name = 'extra'"),
        isNotEmpty);
    raw.close();

    s = open(migrations: [
      (db) => throw StateError('no'),
      (db) => throw StateError('no'),
    ]);
    expect((await s.messages(ref, limit: 5)).single.id, 'a');
  });

  test('a failed migration rolls back and the open fails with a code only',
      () async {
    final s = open(migrations: [
      (db) {
        db.execute('CREATE TABLE a(x)');
        throw StateError('boom with SECRET-TEXT');
      },
    ]);
    Object? error;
    try {
      await s.messages(ref, limit: 1);
    } catch (e) {
      error = e;
    }
    expect(error, isA<ChatStoreException>());
    expect('$error'.contains('SECRET-TEXT'), isFalse);
  });

  test('wipeAll deletes db, wal and shm and the key, and the store reopens empty',
      () async {
    final s = open();
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    expect(dbFile(tmp).existsSync(), isTrue);
    expect(dbFile(tmp, '-wal').existsSync(), isTrue);
    expect(dbFile(tmp, '-shm').existsSync(), isTrue);
    expect(keys.data.containsKey(EncryptedChatStore.defaultKeyName), isTrue);
    final oldKey = keys.data[EncryptedChatStore.defaultKeyName];
    await s.wipeAll();
    expect(dbFile(tmp).existsSync(), isFalse);
    expect(dbFile(tmp, '-wal').existsSync(), isFalse);
    expect(dbFile(tmp, '-shm').existsSync(), isFalse);
    expect(keys.data.containsKey(EncryptedChatStore.defaultKeyName), isFalse);
    // Usable again with a new key.
    expect(await s.messages(ref, limit: 5), isEmpty);
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('b', 2)));
    expect(keys.data[EncryptedChatStore.defaultKeyName], isNot(oldKey));
  });

  test('wipeAll before the first open still clears a leftover key', () async {
    keys.data[EncryptedChatStore.defaultKeyName] = 'cd' * 32;
    final s = open();
    await s.wipeAll();
    expect(keys.data, isEmpty);
  });

  test('errors carry a code only, never SQL parameters or text', () async {
    final s = open();
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    // Break the schema behind the store's back.
    final raw = openKeyed(
        dbFile(tmp).path, keys.data[EncryptedChatStore.defaultKeyName]!);
    raw.execute('DROP TABLE outbox');
    raw.close();
    Object? error;
    try {
      await s.apply(
          ref,
          ChatStoreBatch()
            ..putOutbox.add(entry('1', body: 'PRIVATE-BODY-TEXT-99')));
    } catch (e) {
      error = e;
    }
    expect(error, isA<ChatStoreException>());
    expect('$error'.contains('PRIVATE-BODY-TEXT-99'), isFalse);
    expect('$error', startsWith('ChatStoreException(sqlite_'));
    // The failed batch left nothing half applied.
    expect((await s.messages(ref, limit: 5)).single.id, 'a');
  });

  test('apply is one transaction: a failing batch changes nothing', () async {
    final s = open();
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    final raw = openKeyed(
        dbFile(tmp).path, keys.data[EncryptedChatStore.defaultKeyName]!);
    raw.execute('DROP TABLE outbox');
    raw.close();
    await expectLater(
        s.apply(
            ref,
            ChatStoreBatch()
              ..putMessages.add(msg('b', 2))
              ..putOutbox.add(entry('1'))),
        throwsA(isA<ChatStoreException>()));
    expect((await s.messages(ref, limit: 5)).map((m) => m.id), ['a']);
  });

  test('a busy checkpoint stays due and runs after the reader is gone',
      () async {
    final events = <String>[];
    final s = open(events: events, retry: const Duration(milliseconds: 100));
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1, body: 'TO-GO-1')));
    // A second connection holds a read snapshot: TRUNCATE cannot finish.
    final reader = openKeyed(
        dbFile(tmp).path, keys.data[EncryptedChatStore.defaultKeyName]!);
    reader.execute('BEGIN');
    reader.select('SELECT count(*) FROM msg');
    await s.apply(ref, ChatStoreBatch()..putMessages.add(_tomb('a', 1)));
    expect(events, contains('checkpoint_busy'));
    expect(dbFile(tmp, '-wal').lengthSync(), greaterThan(0));
    reader.execute('COMMIT');
    reader.close();
    await Future<void>.delayed(const Duration(milliseconds: 400));
    expect(dbFile(tmp, '-wal').lengthSync(), 0);
  });
}

ChatMessage _tomb(String id, int seq) => ChatMessage(
      id: id,
      seq: seq,
      rev: 9,
      clientMsgId: 'c-$id',
      sender: const ChatSender(userId: 'u1', name: 'Sara'),
      createdAt: DateTime.utc(2026, 12, 4, 10, seq),
      deletedAt: DateTime.utc(2026, 12, 4, 11),
      deletedBy: 'self',
    );
