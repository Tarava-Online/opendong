import 'dart:io';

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
    final k = keys.data[testKeyName]!;
    expect(RegExp(r'^[0-9a-f]{64}$').hasMatch(k), isTrue);
    expect(keys.data.length, 1);
    // A second store gets a different key.
    final other = TempDir();
    final keys2 = MemoryKeyValueStore();
    final s2 = makeStore(other, keys2);
    await s2.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    expect(keys2.data[testKeyName], isNot(k));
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
    keys.data[testKeyName] = 'ab' * 32;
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
    final oldKey = keys.data[testKeyName]!;
    keys.data.remove(testKeyName);
    final events = <String>[];
    s = open(events: events);
    expect(await s.messages(ref, limit: 5), isEmpty);
    expect(events, contains('key_missing_reset'));
    final newKey = keys.data[testKeyName]!;
    expect(newKey, isNot(oldKey));
  });

  test('an unencrypted file is refused: never read, replaced by an encrypted one',
      () async {
    // A key exists (the normal case), the file on disk is plain SQLite.
    keys.data[testKeyName] = '12' * 32;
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
        dbFile(tmp).path, keys.data[testKeyName]!);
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
        dbFile(tmp).path, keys.data[testKeyName]!);
    expect(raw.userVersion, 2);
    raw.close();

    var ran = 0;
    // The real steps are not exported: build the next one on top of the
    // shipped schema by listing placeholders first (existing files are at
    // version 2).
    s = open(migrations: [
      (db) => throw StateError('v1 must not run again'),
      (db) => throw StateError('v2 must not run again'),
      (db) {
        ran++;
        db.execute('CREATE TABLE extra(x INTEGER)');
      },
    ]);
    expect((await s.messages(ref, limit: 5)).single.id, 'a');
    expect(ran, 1);
    await s.close();
    raw = openKeyed(
        dbFile(tmp).path, keys.data[testKeyName]!);
    expect(raw.userVersion, 3);
    expect(raw.select("SELECT name FROM sqlite_master WHERE name = 'extra'"),
        isNotEmpty);
    raw.close();

    s = open(migrations: [
      (db) => throw StateError('no'),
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
    expect(keys.data.containsKey(testKeyName), isTrue);
    final oldKey = keys.data[testKeyName];
    await s.wipeAll();
    expect(dbFile(tmp).existsSync(), isFalse);
    expect(dbFile(tmp, '-wal').existsSync(), isFalse);
    expect(dbFile(tmp, '-shm').existsSync(), isFalse);
    expect(keys.data.containsKey(testKeyName), isFalse);
    // Usable again with a new key.
    expect(await s.messages(ref, limit: 5), isEmpty);
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('b', 2)));
    expect(keys.data[testKeyName], isNot(oldKey));
  });

  test('wipeAll before the first open still clears a leftover key', () async {
    keys.data[testKeyName] = 'cd' * 32;
    final s = open();
    await s.wipeAll();
    expect(keys.data, isEmpty);
  });

  test('errors carry a code only, never SQL parameters or text', () async {
    final s = open();
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
    // Break the schema behind the store's back.
    final raw = openKeyed(
        dbFile(tmp).path, keys.data[testKeyName]!);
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
        dbFile(tmp).path, keys.data[testKeyName]!);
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

  group('bound to the user', () {
    const userB = 'user-b';
    final keyA = testKeyName;
    final keyB = EncryptedChatStore.keyNameFor(userB);

    EncryptedChatStore openAs(String userId,
        {void Function(File)? deleteFile, List<String>? events}) {
      final s = makeStore(tmp, keys,
          userId: userId, deleteFile: deleteFile, events: events);
      opened.add(s);
      return s;
    }

    List<String> chatFiles() => [
          for (final e in tmp.dir.listSync())
            if (e is File) e.uri.pathSegments.last
        ]..sort();

    test('file and key names come from a hash of the user id', () {
      final tag = EncryptedChatStore.tagFor('user-a');
      expect(tag, matches(RegExp(r'^[0-9a-f]{16}$')));
      expect(EncryptedChatStore.ownerHash('user-a'),
          matches(RegExp(r'^[0-9a-f]{64}$')));
      expect(EncryptedChatStore.ownerHash('user-a').startsWith(tag), isTrue);
      expect(EncryptedChatStore.fileNameFor('user-a'), 'chat-$tag.db');
      expect(EncryptedChatStore.keyNameFor('user-a'), 'chat_db_key_$tag');
      expect(EncryptedChatStore.tagFor('user-a'),
          isNot(EncryptedChatStore.tagFor('user-b')));
      expect(EncryptedChatStore.fileNameFor('user-a').contains('user-a'), isFalse);
    });

    test('two users never share a file or a key', () async {
      final a = openAs('user-a');
      final b = openAs(userB);
      await a.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
      expect(dbFile(tmp).existsSync(), isTrue);
      await b.apply(ref, ChatStoreBatch()..putMessages.add(msg('b', 2)));
      expect(dbFile(tmp, '', userB).existsSync(), isTrue);
      expect(keys.data[keyA], isNot(keys.data[keyB]));
    });

    test(
        'leftover of user A: user B sees nothing and sends nothing of A, and '
        "A's file and key are gone", () async {
      var a = openAs('user-a');
      await a.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.add(msg('a', 1, body: 'A-SECRET'))
            ..putOutbox.add(entry('queued-by-a', body: 'A-OUTBOX')));
      await a.close(); // logout never ran: the files stay behind
      expect(dbFile(tmp).existsSync(), isTrue);
      expect(keys.data.containsKey(keyA), isTrue);

      final b = openAs(userB);
      expect(await b.conversationsWithOutbox(), isEmpty);
      expect(await b.outbox(ref), isEmpty);
      expect(await b.messages(ref, limit: 10), isEmpty);
      expect(dbFile(tmp).existsSync(), isFalse);
      expect(dbFile(tmp, '-wal').existsSync(), isFalse);
      expect(dbFile(tmp, '-shm').existsSync(), isFalse);
      expect(keys.data.containsKey(keyA), isFalse);
      expect(dbFile(tmp, '', userB).existsSync(), isTrue);
      expect(keys.data.containsKey(keyB), isTrue);
    });

    test('a file of another owner under this name is never read', () async {
      final a = openAs('user-a');
      await a.apply(
          ref, ChatStoreBatch()..putOutbox.add(entry('queued-by-a')));
      await a.close();
      // The file and the key of A under B's names (a copy, a restore).
      dbFile(tmp).copySync(dbFile(tmp, '', userB).path);
      keys.data[keyB] = keys.data[keyA]!;
      final events = <String>[];
      final b = openAs(userB, events: events);
      expect(await b.outbox(ref), isEmpty);
      expect(events, contains('owner_mismatch_reset'));
      await b.apply(ref, ChatStoreBatch()..putOutbox.add(entry('b1')));
      expect((await b.outbox(ref)).single.clientMsgId, 'b1');
    });

    test('data without an owner row is not trusted', () async {
      var a = openAs('user-a');
      await a.apply(ref, ChatStoreBatch()..putOutbox.add(entry('old')));
      await a.close();
      final raw = openKeyed(dbFile(tmp).path, keys.data[keyA]!);
      raw.execute('DELETE FROM owner');
      raw.close();
      final events = <String>[];
      a = openAs('user-a', events: events);
      expect(await a.outbox(ref), isEmpty);
      expect(events, contains('owner_missing_reset'));
    });

    test('the owner row holds the hash, never the id', () async {
      final a = openAs('user-a');
      await a.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
      await a.close();
      final raw = openKeyed(dbFile(tmp).path, keys.data[keyA]!);
      final row = raw.select('SELECT user FROM owner').single;
      raw.close();
      expect(row['user'], EncryptedChatStore.ownerHash('user-a'));
    });

    test(
        'wipeLeftovers with nobody signed in removes every chat file and key '
        '(also from older builds) and nothing else', () async {
      final a = openAs('user-a');
      final b = openAs(userB);
      await a.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
      await b.apply(ref, ChatStoreBatch()..putMessages.add(msg('b', 2)));
      await a.close();
      await b.close();
      tmp.file('chat.db').writeAsStringSync('old build');
      tmp.file('chat.db-wal').writeAsStringSync('old build');
      tmp.file('notes.txt').writeAsStringSync('not ours');
      keys.data['chat_db_key'] = 'ab' * 32;
      keys.data['refresh_token'] = 'keep-me';
      keys.data['device_id'] = 'keep-me-too';

      await EncryptedChatStore.wipeLeftovers(tmp.dir, keys);

      expect(chatFiles(), ['notes.txt']);
      expect(keys.data.keys.toSet(), {'refresh_token', 'device_id'});
    });

    test('wipeLeftovers keeps the files and the key of the user it is given',
        () async {
      final a = openAs('user-a');
      final b = openAs(userB);
      await a.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1)));
      await b.apply(ref, ChatStoreBatch()..putMessages.add(msg('b', 2)));
      await a.close();
      await b.close();
      await EncryptedChatStore.wipeLeftovers(tmp.dir, keys,
          keepUserId: userB);
      expect(dbFile(tmp).existsSync(), isFalse);
      expect(dbFile(tmp, '', userB).existsSync(), isTrue);
      expect(keys.data.containsKey(keyA), isFalse);
      expect(keys.data.containsKey(keyB), isTrue);
      final again = openAs(userB);
      expect((await again.messages(ref, limit: 5)).single.id, 'b');
    });

    test('wipeLeftovers on a missing directory is a no-op', () async {
      keys.data['chat_db_key_0123456789abcdef'] = 'ab' * 32;
      final gone = Directory('${tmp.path}/nope');
      await EncryptedChatStore.wipeLeftovers(gone, keys);
      expect(keys.data, isEmpty);
    });
  });

  group('wipeAll that cannot finish', () {
    test('the key goes first, every file is still attempted, the error is '
        'reported at the end and a marker is left', () async {
      final seen = <String>[];
      final s = makeStore(tmp, keys, deleteFile: (f) {
        seen.add('${keys.data.containsKey(testKeyName) ? 'key-present' : 'key-gone'}:'
            '${f.uri.pathSegments.last}');
        // The main file is the one that cannot be removed (SQLite itself
        // removes the log and the index when the connection closes).
        if (f.path.endsWith('.db')) throw const FileSystemException('locked');
        f.deleteSync();
      });
      opened.add(s);
      await s.apply(ref, ChatStoreBatch()..putOutbox.add(entry('o')));
      // A stray file after the failing one in the order of attempts.
      dbFile(tmp, '-journal').writeAsStringSync('stray');

      await expectLater(
          s.wipeAll(),
          throwsA(isA<ChatStoreException>()
              .having((e) => e.code, 'code', 'wipe_incomplete')));

      expect(keys.data.containsKey(testKeyName), isFalse);
      expect(seen, isNotEmpty);
      expect(seen.every((o) => o.startsWith('key-gone:')), isTrue,
          reason: 'the key was deleted before any file');
      expect(dbFile(tmp).existsSync(), isTrue, reason: 'the one that failed');
      expect(dbFile(tmp, '-journal').existsSync(), isFalse,
          reason: 'files after the failing one are still attempted');
      expect(
          tmp
              .file('chat-wipe-pending-${EncryptedChatStore.tagFor(testUser)}')
              .existsSync(),
          isTrue);
      expect(keys.data['chat_wipe_pending'],
          EncryptedChatStore.tagFor(testUser));
    });

    test('the next start retries and clears the marker', () async {
      var s = makeStore(tmp, keys, deleteFile: (f) {
        if (f.path.endsWith('.db')) throw const FileSystemException('locked');
        f.deleteSync();
      });
      await s.apply(ref, ChatStoreBatch()..putOutbox.add(entry('o')));
      await expectLater(s.wipeAll(), throwsA(isA<ChatStoreException>()));
      await s.close();
      expect(dbFile(tmp).existsSync(), isTrue);

      // The same user signs in again: the old file must go BEFORE the open.
      s = makeStore(tmp, keys);
      opened.add(s);
      expect(await s.outbox(ref), isEmpty);
      expect(
          tmp
              .file('chat-wipe-pending-${EncryptedChatStore.tagFor(testUser)}')
              .existsSync(),
          isFalse);
      expect(keys.data.containsKey('chat_wipe_pending'), isFalse);
      await s.apply(ref, ChatStoreBatch()..putOutbox.add(entry('new')));
      expect((await s.outbox(ref)).single.clientMsgId, 'new');
    });

    test('with nobody signed in, the retry removes what the marker names',
        () async {
      final s = makeStore(tmp, keys, deleteFile: (f) {
        if (f.path.endsWith('.db')) throw const FileSystemException('locked');
        f.deleteSync();
      });
      await s.apply(ref, ChatStoreBatch()..putOutbox.add(entry('o')));
      await expectLater(s.wipeAll(), throwsA(isA<ChatStoreException>()));
      await s.close();
      await EncryptedChatStore.wipeLeftovers(tmp.dir, keys);
      expect(tmp.dir.listSync(), isEmpty);
      expect(keys.data, isEmpty);
    });

    test('a failing key delete still removes the files, then reports',
        () async {
      final failingKeys = _KeysThatCannotDelete(testKeyName);
      final s = makeStore(tmp, failingKeys);
      opened.add(s);
      await s.apply(ref, ChatStoreBatch()..putOutbox.add(entry('o')));
      await expectLater(
          s.wipeAll(),
          throwsA(isA<ChatStoreException>()
              .having((e) => e.code, 'code', 'wipe_incomplete')));
      expect(dbFile(tmp).existsSync(), isFalse);
      expect(dbFile(tmp, '-wal').existsSync(), isFalse);
      expect(dbFile(tmp, '-shm').existsSync(), isFalse);
      expect(failingKeys.data['chat_wipe_pending'],
          EncryptedChatStore.tagFor(testUser));
    });

    test('a user whose erasure is pending cannot open until it is done',
        () async {
      var s = makeStore(tmp, keys);
      await s.apply(ref, ChatStoreBatch()..putOutbox.add(entry('o')));
      await s.close();
      // The wipe could not finish and the file still cannot be removed.
      keys.data['chat_wipe_pending'] = EncryptedChatStore.tagFor(testUser);
      s = makeStore(tmp, keys, deleteFile: (f) {
        throw const FileSystemException('locked');
      });
      opened.add(s);
      await expectLater(s.outbox(ref), throwsA(isA<ChatStoreException>()));
    });
  });

  test('a busy checkpoint stays due and runs after the reader is gone',
      () async {
    final events = <String>[];
    final s = open(events: events, retry: const Duration(milliseconds: 100));
    await s.apply(ref, ChatStoreBatch()..putMessages.add(msg('a', 1, body: 'TO-GO-1')));
    // A second connection holds a read snapshot: TRUNCATE cannot finish.
    final reader = openKeyed(
        dbFile(tmp).path, keys.data[testKeyName]!);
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

/// A secure storage whose delete of one key fails (everything else works).
class _KeysThatCannotDelete extends MemoryKeyValueStore {
  _KeysThatCannotDelete(this.stuck);
  final String stuck;

  @override
  Future<void> delete(String key) async {
    if (key == stuck) throw StateError('keystore unavailable');
    return super.delete(key);
  }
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
