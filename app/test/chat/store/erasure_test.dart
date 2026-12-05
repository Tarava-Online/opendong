import 'package:chat_kit/chat_kit.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fakes.dart';
import 'support.dart';

/// "Delete for everyone" and "delete for me" must erase for real (ADR-0010):
/// after a tombstone or a hide, the text cannot be read from the app's files,
/// even by someone who has the key. The scan decrypts COPIES of the database
/// and its WAL and searches the plain bytes, free pages included.
const ref = ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 's1');

const markKeep = 'MARK-KEEP-7f3a91c2';
const markDeleted = 'MARK-DELETED-b81d44e0';
const markHidden = 'MARK-HIDDEN-55c0aa19';
const markControl = 'MARK-CONTROL-91e7d3b6';

const key = '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff';

String filler(int n) => List.generate(n, (i) => 'x${i % 10}').join();

ChatMessage msg(String id, int seq, String body, {ReplyPreview? replyTo}) =>
    ChatMessage(
      id: id,
      seq: seq,
      rev: 1,
      clientMsgId: 'c-$id',
      sender: const ChatSender(userId: 'u1', name: 'Sara'),
      body: body,
      replyTo: replyTo,
      createdAt: DateTime.utc(2026, 12, 4, 10, seq),
    );

void main() {
  late TempDir tmp;
  setUp(() => tmp = TempDir());
  tearDown(() => tmp.dispose());

  test(
      'NEGATIVE CONTROL: with secure_delete OFF and WAL the scan finds the '
      'residue of a deleted row inside a larger row', () async {
    final db = openKeyed(dbFile(tmp).path, key);
    db.execute('PRAGMA journal_mode = WAL');
    db.execute('PRAGMA secure_delete = OFF');
    expect(db.select('PRAGMA secure_delete').first.columnAt(0), 0);
    db.execute('CREATE TABLE t(id TEXT PRIMARY KEY, body TEXT)');
    db.execute('INSERT INTO t VALUES (?, ?)', ['keep', 'a $markKeep a']);
    db.execute('INSERT INTO t VALUES (?, ?)',
        ['gone', '${filler(300)} $markControl ${filler(300)}']);
    db.execute("DELETE FROM t WHERE id = 'gone'");
    // Even after the log is merged into the file and truncated, the deleted
    // row's bytes are still in the free space of the page.
    db.execute('PRAGMA wal_checkpoint(TRUNCATE)');
    expect(dbFile(tmp, '-wal').lengthSync(), 0);

    final image = await decryptedImage(tmp, key);
    expect(containsBytes(image, markKeep), isTrue,
        reason: 'the scan itself works and the kept row is still there');
    expect(containsBytes(image, markControl), isTrue,
        reason: 'without secure_delete the deleted row is still readable');
    db.close();
  });

  test(
      'NEGATIVE CONTROL 2: secure_delete ON but no checkpoint: the old frames '
      'in the WAL still hold the text', () async {
    final db = openKeyed(dbFile(tmp).path, key);
    db.execute('PRAGMA journal_mode = WAL');
    db.execute('PRAGMA secure_delete = ON');
    db.execute('CREATE TABLE t(id TEXT PRIMARY KEY, body TEXT)');
    db.execute('INSERT INTO t VALUES (?, ?)', ['keep', 'a $markKeep a']);
    db.execute('INSERT INTO t VALUES (?, ?)',
        ['gone', '${filler(300)} $markControl ${filler(300)}']);
    db.execute("DELETE FROM t WHERE id = 'gone'");
    expect(dbFile(tmp, '-wal').lengthSync(), greaterThan(0));
    expect(containsBytes(await decryptedImage(tmp, key), markControl), isTrue,
        reason: 'an older WAL frame keeps the row until the checkpoint');
    db.close();
  });

  test(
      'the same steps with secure_delete ON and a TRUNCATE checkpoint leave '
      'no residue (raw control for the production settings)', () async {
    final db = openKeyed(dbFile(tmp).path, key);
    db.execute('PRAGMA journal_mode = WAL');
    db.execute('PRAGMA secure_delete = ON');
    db.execute('CREATE TABLE t(id TEXT PRIMARY KEY, body TEXT)');
    db.execute('INSERT INTO t VALUES (?, ?)', ['keep', 'a $markKeep a']);
    db.execute('INSERT INTO t VALUES (?, ?)',
        ['gone', '${filler(300)} $markControl ${filler(300)}']);
    expect(containsBytes(await decryptedImage(tmp, key), markControl), isTrue);
    db.execute("DELETE FROM t WHERE id = 'gone'");
    db.execute('PRAGMA wal_checkpoint(TRUNCATE)');
    expect(dbFile(tmp, '-wal').lengthSync(), 0);
    final image = await decryptedImage(tmp, key);
    expect(containsBytes(image, markKeep), isTrue);
    expect(containsBytes(image, markControl), isFalse);
    db.close();
  });

  test('a tombstone and a hide erase the text from the decrypted db and WAL',
      () async {
    final keys = MemoryKeyValueStore();
    final store = makeStore(tmp, keys);
    addTearDown(store.close);

    final deletedBody = '${filler(300)} $markDeleted ${filler(300)}';
    // Larger than a page: the text lives in overflow pages.
    final hiddenBody = '$markHidden ${filler(4000)} $markHidden';
    final keep = msg('keep', 1, 'kept $markKeep');
    final target = msg('del', 2, deletedBody);
    final quoted = msg('hid', 3, hiddenBody);
    final reply = msg('reply', 4, 'reply text',
        replyTo: ReplyPreview(
            messageId: 'del',
            seq: 2,
            state: ReplyState.visible,
            sender: target.sender,
            excerpt: '$markDeleted excerpt'));
    final reply2 = msg('reply2', 5, 'reply two',
        replyTo: ReplyPreview(
            messageId: 'hid',
            seq: 3,
            state: ReplyState.visible,
            sender: quoted.sender,
            excerpt: '$markHidden excerpt'));
    await store.apply(
        ref,
        ChatStoreBatch()
          ..putMessages.addAll([keep, target, quoted, reply, reply2])
          ..meta = ConversationMeta(
              syncedRev: 3,
              pin: ChatPin(message: target, pinnedAt: DateTime.utc(2026))));

    final key = keys.data['chat_db_key']!;
    // Positive control with the PRODUCTION file: the scan sees all the text.
    var image = await decryptedImage(tmp, key);
    for (final m in [markKeep, markDeleted, markHidden]) {
      expect(containsBytes(image, m), isTrue, reason: '$m before the purge');
    }
    expect(dbFile(tmp, '-wal').lengthSync(), greaterThan(0));

    // Delete for everyone (tombstone), delete for me (hide).
    final tomb = ChatMessage(
      id: 'del',
      seq: 2,
      rev: 2,
      clientMsgId: 'c-del',
      sender: target.sender,
      createdAt: target.createdAt,
      deletedAt: DateTime.utc(2026, 12, 4, 11),
      deletedBy: 'self',
    );
    await store.apply(ref, ChatStoreBatch()..putMessages.add(tomb));
    await store.apply(ref, ChatStoreBatch()..addHiddenIds.add('hid'));

    // Reads are served by the store: the log is truncated, nothing pending.
    await store.messages(ref, limit: 10);
    expect(dbFile(tmp, '-wal').lengthSync(), 0,
        reason: 'wal_checkpoint(TRUNCATE) ran after the purge');
    image = await decryptedImage(tmp, key);
    expect(containsBytes(image, markKeep), isTrue,
        reason: 'only the deleted rows go');
    expect(containsBytes(image, markDeleted), isFalse,
        reason: 'tombstoned body and the excerpt in the reply and the pin');
    expect(containsBytes(image, markHidden), isFalse,
        reason: 'hidden body (overflow pages) and the excerpt in the reply');

    // And the API view agrees.
    final msgs = await store.messages(ref, limit: 10);
    expect(msgs.map((m) => m.id), ['keep', 'del', 'reply', 'reply2']);
    expect(msgs[1].body, isNull);
    expect(msgs[2].replyTo!.state, ReplyState.deleted);
    expect(msgs[3].replyTo!.state, ReplyState.hidden);
    expect((await store.meta(ref))!.pin, isNull);
  });

  test('wipeConversation and reset leave no text behind either', () async {
    final keys = MemoryKeyValueStore();
    final store = makeStore(tmp, keys);
    addTearDown(store.close);
    await store.apply(
        ref,
        ChatStoreBatch()
          ..putMessages.add(msg('a', 1, '$markDeleted ${filler(200)}'))
          ..putOutbox.add(OutboxEntry(
              clientMsgId: 'o',
              body: '$markHidden ${filler(100)}',
              createdAt: DateTime.utc(2026))));
    final k = keys.data['chat_db_key']!;
    expect(containsBytes(await decryptedImage(tmp, k), markDeleted), isTrue);
    await store.reset(ref);
    await store.outbox(ref); // runs the pending checkpoint
    var image = await decryptedImage(tmp, k);
    expect(containsBytes(image, markDeleted), isFalse);
    expect(containsBytes(image, markHidden), isTrue,
        reason: 'reset keeps the outbox');
    await store.wipeConversation(ref);
    await store.outbox(ref);
    image = await decryptedImage(tmp, k);
    expect(containsBytes(image, markHidden), isFalse);
  });
}
