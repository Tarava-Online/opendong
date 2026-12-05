import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:chat_kit/chat_kit.dart';
import 'package:crypto/crypto.dart';
import 'package:sqlite3/sqlite3.dart';

import '../../auth/session_store.dart';

/// Thrown by [EncryptedChatStore]. Carries a short code only: never a body, a
/// name, a draft, an SQL parameter or the text of the underlying exception
/// (SQLite exception messages can quote parameters).
class ChatStoreException implements Exception {
  const ChatStoreException(this.code);
  final String code;

  @override
  String toString() => 'ChatStoreException($code)';
}

/// One step of the schema history: moves a database from version `i` to
/// `i + 1`. Runs inside a transaction.
typedef ChatStoreMigration = void Function(Database db);

/// The schema as version 1. Never edit a released step: add a new one.
void _migrateToV1(Database db) {
  db.execute('''
CREATE TABLE conv(
  key TEXT NOT NULL PRIMARY KEY,
  tenant TEXT NOT NULL,
  kind TEXT NOT NULL,
  subject TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE meta(
  conv TEXT NOT NULL PRIMARY KEY REFERENCES conv(key) ON DELETE CASCADE,
  json TEXT NOT NULL,
  pin TEXT,
  pin_id TEXT
) WITHOUT ROWID;
CREATE TABLE msg(
  conv TEXT NOT NULL REFERENCES conv(key) ON DELETE CASCADE,
  id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  rev INTEGER NOT NULL,
  reply_to TEXT,
  json TEXT NOT NULL,
  PRIMARY KEY(conv, id)
) WITHOUT ROWID;
CREATE INDEX msg_seq ON msg(conv, seq);
CREATE INDEX msg_reply ON msg(conv, reply_to) WHERE reply_to IS NOT NULL;
CREATE TABLE tomb(
  conv TEXT NOT NULL REFERENCES conv(key) ON DELETE CASCADE,
  id TEXT NOT NULL,
  PRIMARY KEY(conv, id)
) WITHOUT ROWID;
CREATE TABLE hidden(
  conv TEXT NOT NULL REFERENCES conv(key) ON DELETE CASCADE,
  id TEXT NOT NULL,
  PRIMARY KEY(conv, id)
) WITHOUT ROWID;
CREATE TABLE outbox(
  ord INTEGER PRIMARY KEY AUTOINCREMENT,
  conv TEXT NOT NULL REFERENCES conv(key) ON DELETE CASCADE,
  client_msg_id TEXT NOT NULL,
  json TEXT NOT NULL,
  UNIQUE(conv, client_msg_id)
);
''');
}

/// Version 2: who owns the file. One row, the SHA-256 of the user id. A file
/// whose owner is missing (it predates this table) or is another user is never
/// read: it is deleted and recreated.
void _migrateToV2(Database db) {
  db.execute('''
CREATE TABLE owner(
  id INTEGER NOT NULL PRIMARY KEY CHECK(id = 1),
  user TEXT NOT NULL
);
''');
}

final List<ChatStoreMigration> _migrations = [_migrateToV1, _migrateToV2];

/// Encrypted, erasing [ChatStore] over `package:sqlite3` built as SQLite3
/// Multiple Ciphers (ADR-0010, "Local store and erasure").
///
/// - The file is encrypted with a random 256-bit key kept in the platform
///   secure storage (Android Keystore). There is never a plaintext fallback:
///   if the library has no cipher, or any open step fails, [ChatStoreException]
///   is thrown.
/// - The store belongs to one user. The file name and the key name come from a
///   hash of the user id, so two users never share either, and an `owner` row
///   inside the file is checked at open (a mismatch deletes the file).
///   [wipeLeftovers] removes whatever another user, or nobody, left behind.
/// - `secure_delete` is ON (read back), the journal is WAL, and a purge is
///   followed by `wal_checkpoint(TRUNCATE)` so old pages do not stay in the
///   log. No full text index and no virtual table exists.
/// - A wrong, missing or unreadable key (or a plaintext or newer-schema file)
///   deletes the file and starts empty: this is a cache, the outbox of an
///   unreadable file is lost.
/// - Nothing here logs; errors carry a code only.
class EncryptedChatStore implements ChatStore {
  EncryptedChatStore({
    required this.userId,
    required this.directory,
    required this.keys,
    List<ChatStoreMigration>? migrations,
    this.onEvent,
    this.random,
    this.deleteFile,
    this.checkpointRetry = const Duration(seconds: 5),
  }) : _migrationList = migrations ?? _migrations;

  /// SHA-256 of [userId], hex. What the `owner` row holds.
  static String ownerHash(String userId) =>
      sha256.convert(utf8.encode(userId)).toString();

  /// First 16 hex characters of [ownerHash]: the part of the file and key name
  /// that tells users apart.
  static String tagFor(String userId) => ownerHash(userId).substring(0, 16);

  static String fileNameFor(String userId) => 'chat-${tagFor(userId)}.db';
  static String keyNameFor(String userId) => 'chat_db_key_${tagFor(userId)}';

  static const _suffixes = ['', '-wal', '-shm', '-journal'];

  /// Names from builds before the per-user binding; their owner is unknown.
  static const _legacyTag = 'legacy';
  static final _dbFilePattern =
      RegExp(r'^chat(?:-([0-9a-f]{16}))?\.db(?:-wal|-shm|-journal)?$');
  static final _keyPattern = RegExp(r'^chat_db_key(?:_([0-9a-f]{16}))?$');
  static final _tagPattern = RegExp(r'^(?:[0-9a-f]{16}|legacy)$');

  /// "A wipe did not finish": the tags (not the ids) of the users whose files
  /// or key may still exist. Kept in a file next to the databases AND in the
  /// secure storage, so one of them failing does not lose it.
  static const _pendingFilePrefix = 'chat-wipe-pending-';
  static const _pendingKeyName = 'chat_wipe_pending';

  /// The signed-in user this store belongs to.
  final String userId;

  /// Where the database lives: the app-private (not backed up) directory.
  final Future<Directory> Function() directory;
  final SecureKeyValueStore keys;
  final Duration checkpointRetry;

  /// For tests: how a file is deleted (default: `File.deleteSync`).
  final void Function(File file)? deleteFile;

  String get fileName => fileNameFor(userId);
  String get keyName => keyNameFor(userId);

  /// Receives a short code for notable events (key missing, unreadable file,
  /// busy checkpoint): never content.
  final void Function(String code)? onEvent;

  /// For tests; defaults to `Random.secure()`.
  final Random? random;

  final List<ChatStoreMigration> _migrationList;

  Database? _db;
  bool _closed = false;
  bool _checkpointDue = false;
  Timer? _checkpointTimer;
  Future<void> _queue = Future<void>.value();

  void _event(String code) => onEvent?.call(code);

  // ---- plumbing ----

  /// Runs [op] after everything queued before it. Any failure leaves as a
  /// [ChatStoreException] with a code only.
  Future<T> _run<T>(FutureOr<T> Function() op) {
    final done = _queue.then((_) async {
      try {
        return await op();
      } on ChatStoreException {
        rethrow;
      } on SqliteException catch (e) {
        throw ChatStoreException('sqlite_${e.resultCode}');
      } catch (_) {
        throw const ChatStoreException('store_error');
      }
    });
    _queue = done.then<void>((_) {}, onError: (Object _) {});
    return done;
  }

  Future<T> _withDb<T>(T Function(Database db) op) => _run(() async {
        if (_closed) throw const ChatStoreException('closed');
        final db = _db ??= await _open();
        final out = op(db);
        _maybeCheckpoint(db);
        return out;
      });

  String _newKey() {
    final r = random ?? Random.secure();
    return [
      for (var i = 0; i < 32; i++) r.nextInt(256).toRadixString(16).padLeft(2, '0')
    ].join();
  }

  Future<File> _file(String suffix) async {
    final dir = await directory();
    return File('${dir.path}${Platform.pathSeparator}$fileName$suffix');
  }

  /// Deletes [f]; true when it is gone afterwards (also if it never existed).
  static bool _remove(File f, void Function(File)? del) {
    if (!f.existsSync()) return true;
    try {
      (del ?? (File x) => x.deleteSync())(f);
      return true;
    } on FileSystemException {
      return !f.existsSync(); // somebody else removed it meanwhile
    }
  }

  /// Tries every file of this store, then reports. Throws after the last one.
  Future<void> _deleteFiles() async {
    var failed = false;
    for (final s in _suffixes) {
      if (!_remove(await _file(s), deleteFile)) failed = true;
    }
    if (failed) throw const ChatStoreException('delete_failed');
  }

  // ---- leftovers and the "wipe pending" marker ----

  static Future<void> _leftoverQueue = Future<void>.value();

  /// Removes every chat database (with its `-wal`, `-shm` and `-journal`) and
  /// every chat key that does not belong to [keepUserId] (all of them when it
  /// is null: nobody is signed in), plus whatever a failed [wipeAll] marked as
  /// pending, even for [keepUserId]. Other secure storage entries are never
  /// touched. Every item is attempted; if any could not be removed the marker
  /// is (re)written and [ChatStoreException] `wipe_incomplete` is thrown after
  /// the last one. Calls run one at a time.
  static Future<void> wipeLeftovers(
    Directory dir,
    SecureKeyValueStore keyStorage, {
    String? keepUserId,
    void Function(File file)? deleteFile,
  }) {
    final run = _leftoverQueue
        .then((_) => _wipeLeftovers(dir, keyStorage, keepUserId, deleteFile));
    _leftoverQueue = run.then<void>((_) {}, onError: (Object _) {});
    return run;
  }

  static Future<void> _wipeLeftovers(Directory dir, SecureKeyValueStore ks,
      String? keepUserId, void Function(File)? del) async {
    final keep = keepUserId == null ? null : tagFor(keepUserId);
    final pending = await _readPending(dir, ks);
    bool doomed(String tag) => tag != keep || pending.contains(tag);
    final failed = <String>{};
    var incomplete = false;

    try {
      if (dir.existsSync()) {
        for (final e in dir.listSync(followLinks: false)) {
          if (e is! File) continue;
          final m = _dbFilePattern.firstMatch(e.uri.pathSegments.last);
          if (m == null) continue;
          final tag = m.group(1) ?? _legacyTag;
          if (doomed(tag) && !_remove(e, del)) failed.add(tag);
        }
      }
    } on FileSystemException {
      incomplete = true; // the directory could not be listed
    }

    Set<String> names = const {};
    try {
      names = await ks.keyNames();
    } catch (_) {
      incomplete = true;
    }
    for (final name in names) {
      final m = _keyPattern.firstMatch(name);
      if (m == null) continue;
      final tag = m.group(1) ?? _legacyTag;
      if (!doomed(tag)) continue;
      try {
        await ks.delete(name);
      } catch (_) {
        failed.add(tag);
      }
    }

    if (failed.isEmpty && !incomplete) {
      if (pending.isNotEmpty) await _clearPending(dir, ks);
      return;
    }
    if (failed.isNotEmpty) await _writePending(dir, ks, failed);
    throw const ChatStoreException('wipe_incomplete');
  }

  /// One empty file per pending tag, the tag in its name: this code never
  /// writes content to disk.
  static String _pendingPath(Directory dir, String tag) =>
      '${dir.path}${Platform.pathSeparator}$_pendingFilePrefix$tag';

  static Set<String> _parseTags(String text) => {
        for (final t in text.split(','))
          if (_tagPattern.hasMatch(t.trim())) t.trim()
      };

  static Future<Set<String>> _readPending(
      Directory dir, SecureKeyValueStore ks) async {
    final out = <String>{};
    try {
      if (dir.existsSync()) {
        for (final e in dir.listSync(followLinks: false)) {
          final name = e.uri.pathSegments.last;
          if (e is File && name.startsWith(_pendingFilePrefix)) {
            out.addAll(_parseTags(name.substring(_pendingFilePrefix.length)));
          }
        }
      }
    } catch (_) {}
    try {
      final v = await ks.read(_pendingKeyName);
      if (v != null) out.addAll(_parseTags(v));
    } catch (_) {}
    return out;
  }

  /// Best effort, each place on its own: a marker that cannot be written
  /// anywhere cannot be helped.
  static Future<void> _writePending(
      Directory dir, SecureKeyValueStore ks, Set<String> tags) async {
    try {
      dir.createSync(recursive: true);
      for (final t in tags) {
        File(_pendingPath(dir, t)).createSync();
      }
    } catch (_) {}
    try {
      await ks.write(_pendingKeyName, tags.join(','));
    } catch (_) {}
  }

  static Future<void> _clearPending(
      Directory dir, SecureKeyValueStore ks) async {
    try {
      if (dir.existsSync()) {
        for (final e in dir.listSync(followLinks: false)) {
          if (e is File &&
              e.uri.pathSegments.last.startsWith(_pendingFilePrefix)) {
            e.deleteSync();
          }
        }
      }
    } catch (_) {}
    try {
      await ks.delete(_pendingKeyName);
    } catch (_) {}
  }

  static final _hexKey = RegExp(r'^[0-9a-f]{64}$');

  Future<Database> _open() async {
    final dir = await directory();
    dir.createSync(recursive: true);
    // Before anything of this user is opened (and awaited): what another user,
    // or nobody, left behind goes first. A failure only stops the open when
    // this user's own files were meant to be erased and could not be.
    try {
      await wipeLeftovers(dir, keys, keepUserId: userId, deleteFile: deleteFile);
    } on ChatStoreException {
      if ((await _readPending(dir, keys)).contains(tagFor(userId))) rethrow;
      _event('leftover_wipe_failed');
    }
    final path = (await _file('')).path;

    var key = await keys.read(keyName);
    if (key == null || !_hexKey.hasMatch(key)) {
      // No usable key: whatever file exists can never be read again.
      if (File(path).existsSync()) _event('key_missing_reset');
      await _deleteFiles();
      key = _newKey();
      await keys.write(keyName, key);
    }

    for (var attempt = 0;; attempt++) {
      final db = sqlite3.open(path);
      try {
        _prepare(db, key);
        return db;
      } on _Unreadable catch (u) {
        db.close();
        if (attempt > 0) throw const ChatStoreException('unreadable_twice');
        // Wrong key, plaintext, damaged, newer or foreign file: a cache, start
        // empty.
        _event(u.code);
        await _deleteFiles();
      } catch (_) {
        db.close();
        rethrow;
      }
    }
  }

  /// Key, verify, assert, pragmas, migrate. Throws [_Unreadable] when the file
  /// cannot be read with this key, [ChatStoreException] for anything that must
  /// stop the open.
  void _prepare(Database db, String key) {
    // The key never fails by itself; the verify read below is what proves it.
    db.execute("PRAGMA key = \"x'$key'\"");
    final cipher = db.select('PRAGMA cipher');
    if (cipher.isEmpty || '${cipher.first.columnAt(0)}'.isEmpty) {
      // The library has no cipher: never continue unencrypted.
      throw const ChatStoreException('no_cipher');
    }
    try {
      db.select('SELECT count(*) FROM sqlite_master');
    } on SqliteException catch (e) {
      if (e.resultCode == 26 || e.resultCode == 11) throw _Unreadable();
      rethrow;
    }

    db.execute('PRAGMA secure_delete = ON');
    if (_pragmaInt(db, 'secure_delete') != 1) {
      throw const ChatStoreException('secure_delete_off');
    }
    final mode = db.select('PRAGMA journal_mode = WAL').first.columnAt(0);
    if ('$mode'.toLowerCase() != 'wal') {
      throw const ChatStoreException('journal_mode');
    }
    db.execute('PRAGMA foreign_keys = ON');
    if (_pragmaInt(db, 'foreign_keys') != 1) {
      throw const ChatStoreException('foreign_keys_off');
    }
    // Same-process durability without needing full sync on every commit in WAL.
    db.execute('PRAGMA synchronous = NORMAL');

    final version = db.userVersion;
    if (version > _migrationList.length) throw _Unreadable();
    if (version < _migrationList.length) {
      db.execute('BEGIN IMMEDIATE');
      try {
        for (var v = version; v < _migrationList.length; v++) {
          _migrationList[v](db);
        }
        db.userVersion = _migrationList.length;
        db.execute('COMMIT');
      } catch (_) {
        if (!db.autocommit) db.execute('ROLLBACK');
        rethrow;
      }
    }

    // The file must be this user's. Empty and unowned: claim it. Anything else
    // (data but no owner, another owner) is never read.
    final me = ownerHash(userId);
    final owner = db.select('SELECT user FROM owner');
    if (owner.isEmpty) {
      if (db.select('SELECT 1 FROM conv LIMIT 1').isNotEmpty) {
        throw _Unreadable('owner_missing_reset');
      }
      db.execute('INSERT INTO owner(id, user) VALUES (1, ?)', [me]);
    } else if (owner.first['user'] != me) {
      throw _Unreadable('owner_mismatch_reset');
    }
  }

  int _pragmaInt(Database db, String name) {
    final rows = db.select('PRAGMA $name');
    return rows.isEmpty ? -1 : (rows.first.columnAt(0) as num).toInt();
  }

  T _tx<T>(Database db, T Function() body) {
    db.execute('BEGIN IMMEDIATE');
    try {
      final out = body();
      db.execute('COMMIT');
      return out;
    } catch (_) {
      if (!db.autocommit) db.execute('ROLLBACK');
      rethrow;
    }
  }

  // ---- checkpoint ----

  void _requestCheckpoint() {
    _checkpointDue = true;
  }

  /// Runs the pending `wal_checkpoint(TRUNCATE)`. A reader can make it busy;
  /// then it stays due, is retried by a timer and after the next operation.
  void _maybeCheckpoint(Database db) {
    if (!_checkpointDue) return;
    var busy = true;
    try {
      final r = db.select('PRAGMA wal_checkpoint(TRUNCATE)');
      busy = r.isEmpty || (r.first.columnAt(0) as num).toInt() != 0;
    } on SqliteException {
      busy = true;
    }
    _checkpointDue = busy;
    _checkpointTimer?.cancel();
    _checkpointTimer = null;
    if (busy && !_closed) {
      _event('checkpoint_busy');
      _checkpointTimer = Timer(checkpointRetry, () {
        _checkpointTimer = null;
        if (_closed || !_checkpointDue) return;
        unawaited(_withDb<void>((_) {}).catchError((Object _) {}));
      });
    }
  }

  // ---- reads ----

  Set<String> _ids(Database db, String table, String conv) => {
        for (final r in db.select('SELECT id FROM $table WHERE conv = ?', [conv]))
          r['id'] as String
      };

  ChatMessage? _decodeMsg(Object? json) {
    try {
      return ChatMessage.fromJson(jsonDecode(json as String));
    } catch (_) {
      return null; // an unreadable row is skipped, never reported with content
    }
  }

  @override
  Future<ConversationMeta?> meta(ConversationRef ref) =>
      _withDb((db) => _readMeta(db, ref.key));

  @override
  Future<List<ChatMessage>> messages(ConversationRef ref,
          {int? beforeSeq, required int limit}) =>
      _withDb((db) {
        final rows = db.select(
            'SELECT json FROM msg WHERE conv = ?1 AND (?2 IS NULL OR seq < ?2) '
            'ORDER BY seq DESC LIMIT ?3',
            [ref.key, beforeSeq, limit]);
        return <ChatMessage>[
          for (final r in rows.toList().reversed) ?_decodeMsg(r['json'])
        ];
      });

  @override
  Future<Set<String>> tombstoneIds(ConversationRef ref) =>
      _withDb((db) => _ids(db, 'tomb', ref.key));

  @override
  Future<Set<String>> hiddenIds(ConversationRef ref) =>
      _withDb((db) => _ids(db, 'hidden', ref.key));

  OutboxEntry? _decodeOutbox(Object? json) {
    try {
      final m = (jsonDecode(json as String) as Map).cast<String, Object?>();
      return OutboxEntry(
        clientMsgId: m['client_msg_id'] as String,
        body: m['body'] as String,
        replyToId: m['reply_to_id'] as String?,
        mentions: [
          for (final x in (m['mentions'] as List? ?? const []))
            MentionInput(
              userId: (x as Map)['user_id'] as String,
              offset: (x['offset'] as num).toInt(),
              length: (x['length'] as num).toInt(),
            )
        ],
        createdAt: DateTime.parse(m['created_at'] as String),
        status: m['status'] == 'failed'
            ? OutboxStatus.failed
            : OutboxStatus.pending,
        attempts: (m['attempts'] as num?)?.toInt() ?? 0,
        failureCode: m['failure_code'] == null
            ? null
            : ChatErrorCode.parse(m['failure_code']),
      );
    } catch (_) {
      return null;
    }
  }

  @override
  Future<List<OutboxEntry>> outbox(ConversationRef ref) => _withDb((db) {
        final rows = db.select(
            'SELECT json FROM outbox WHERE conv = ? ORDER BY ord', [ref.key]);
        return <OutboxEntry>[
          for (final r in rows) ?_decodeOutbox(r['json'])
        ];
      });

  @override
  Future<List<ConversationRef>> conversationsWithOutbox() => _withDb((db) {
        final rows = db.select(
            'SELECT c.tenant, c.kind, c.subject FROM outbox o '
            'JOIN conv c ON c.key = o.conv GROUP BY c.key ORDER BY MIN(o.ord)');
        return [
          for (final r in rows)
            ConversationRef(
                tenantId: r['tenant'] as String,
                kind: r['kind'] as String,
                subjectId: r['subject'] as String)
        ];
      });

  // ---- writes ----

  @override
  Future<void> apply(ConversationRef ref, ChatStoreBatch batch) =>
      _withDb((db) {
        if (batch.isEmpty) return;
        final purged = _tx(db, () => _apply(db, ref, batch));
        if (purged) _requestCheckpoint();
      });

  static ReplyPreview _preview(ReplyPreview r, {required bool hidden}) =>
      hidden ? r.asHidden() : r.asDeleted();

  static bool _isFinal(ReplyPreview r) =>
      r.state == ReplyState.deleted || r.state == ReplyState.hidden;

  /// Returns true when something was erased (a checkpoint is then due).
  bool _apply(Database db, ConversationRef ref, ChatStoreBatch b) {
    final key = ref.key;
    var purged = false;
    db.execute(
        'INSERT OR IGNORE INTO conv(key, tenant, kind, subject) VALUES (?,?,?,?)',
        [key, ref.tenantId, ref.kind, ref.subjectId]);

    final tombs = _ids(db, 'tomb', key);
    final hidden = _ids(db, 'hidden', key);
    final newTombs = <String>{};

    // Messages. A stale or hidden copy is dropped; a reply that quotes an id
    // already known as tombstone or hidden is stored without the excerpt.
    for (final m in b.putMessages) {
      if (hidden.contains(m.id) || b.addHiddenIds.contains(m.id)) continue;
      // A live copy of an id known as tombstone is stale: never stored again.
      if (tombs.contains(m.id) && !m.isTombstone) continue;
      final old = db.select(
          'SELECT rev FROM msg WHERE conv = ? AND id = ?', [key, m.id]);
      if (old.isNotEmpty && m.rev <= (old.first['rev'] as num).toInt()) continue;
      var msg = m;
      final r = m.replyTo;
      if (r != null && !_isFinal(r)) {
        if (hidden.contains(r.messageId) || b.addHiddenIds.contains(r.messageId)) {
          msg = m.copyWith(replyTo: r.asHidden());
        } else if (tombs.contains(r.messageId) ||
            b.addTombstoneIds.contains(r.messageId)) {
          msg = m.copyWith(replyTo: r.asDeleted());
        }
      }
      _putMsg(db, key, msg);
      // An edit overwrites the old row: its text lives on in the log.
      if (old.isNotEmpty) purged = true;
      if (msg.isTombstone && tombs.add(msg.id)) {
        newTombs.add(msg.id);
        db.execute('INSERT OR IGNORE INTO tomb(conv, id) VALUES (?, ?)',
            [key, msg.id]);
        purged = true;
      }
    }
    for (final id in b.addTombstoneIds) {
      if (tombs.add(id)) {
        db.execute(
            'INSERT OR IGNORE INTO tomb(conv, id) VALUES (?, ?)', [key, id]);
      }
      newTombs.add(id);
    }
    for (final id in newTombs) {
      // A live copy of a tombstoned id must not survive (body, mentions).
      final row =
          db.select('SELECT json FROM msg WHERE conv = ? AND id = ?', [key, id]);
      if (row.isNotEmpty) {
        final stored = _decodeMsg(row.first['json']);
        if (stored == null || !stored.isTombstone) {
          db.execute('DELETE FROM msg WHERE conv = ? AND id = ?', [key, id]);
        }
      }
      _scrubQuotes(db, key, id, hidden: false);
      purged = true;
    }

    for (final id in b.removeMessageIds) {
      db.execute('DELETE FROM msg WHERE conv = ? AND id = ?', [key, id]);
      purged = true;
    }

    for (final id in b.addHiddenIds) {
      db.execute('INSERT OR IGNORE INTO hidden(conv, id) VALUES (?, ?)', [key, id]);
      hidden.add(id);
      db.execute('DELETE FROM msg WHERE conv = ? AND id = ?', [key, id]);
      _scrubQuotes(db, key, id, hidden: true);
      purged = true;
    }

    for (final e in b.replyPreviewUpdates.entries) {
      if (tombs.contains(e.key) || hidden.contains(e.key)) continue;
      final rows = db.select(
          'SELECT id, json FROM msg WHERE conv = ? AND reply_to = ?',
          [key, e.key]);
      for (final r in rows) {
        final m = _decodeMsg(r['json']);
        if (m == null) continue;
        final next = m.copyWith(replyTo: e.value);
        if (jsonEncode(next.toJson()) == r['json']) continue;
        _putMsg(db, key, next);
        purged = true; // the old excerpt lives on in the log
      }
    }

    for (final d in b.deletedAccounts) {
      final rows = db.select('SELECT json FROM msg WHERE conv = ?', [key]);
      for (final r in rows.toList()) {
        final m = _decodeMsg(r['json']);
        if (m == null) continue;
        final rewritten = m.rewriteDeletedAccount(d.userId, d.name);
        final next = jsonEncode(rewritten.toJson());
        if (next != r['json']) _putMsg(db, key, rewritten);
      }
      purged = true;
    }

    // Meta last: a pin that quotes an erased id never comes back.
    ConversationMeta? meta = b.meta;
    if (meta == null && b.deletedAccounts.isNotEmpty) {
      meta = _readMeta(db, key);
    }
    if (meta != null) {
      for (final d in b.deletedAccounts) {
        meta = _rewriteMeta(meta!, d);
      }
      _writeMeta(db, key, meta!, tombs, hidden);
    } else {
      db.execute(
          'UPDATE meta SET pin = NULL, pin_id = NULL WHERE conv = ?1 AND pin_id IN '
          '(SELECT id FROM tomb WHERE conv = ?1 UNION SELECT id FROM hidden WHERE conv = ?1)',
          [key]);
    }

    for (final o in b.putOutbox) {
      final json = jsonEncode(o.toJson());
      final upd = db.select(
          'UPDATE outbox SET json = ? WHERE conv = ? AND client_msg_id = ? '
          'RETURNING ord',
          [json, key, o.clientMsgId]);
      if (upd.isEmpty) {
        db.execute(
            'INSERT INTO outbox(conv, client_msg_id, json) VALUES (?,?,?)',
            [key, o.clientMsgId, json]);
      }
    }
    for (final id in b.removeOutbox) {
      db.execute(
          'DELETE FROM outbox WHERE conv = ? AND client_msg_id = ?', [key, id]);
    }
    return purged;
  }

  void _putMsg(Database db, String key, ChatMessage m) {
    db.execute(
        'INSERT OR REPLACE INTO msg(conv, id, seq, rev, reply_to, json) '
        'VALUES (?,?,?,?,?,?)',
        [
          key,
          m.id,
          m.seq,
          m.rev,
          m.replyTo?.messageId,
          jsonEncode(m.toJson()),
        ]);
  }

  /// Every cached reply that quotes [id] loses the excerpt (and for a hidden
  /// id also the sender).
  void _scrubQuotes(Database db, String key, String id, {required bool hidden}) {
    final rows = db.select(
        'SELECT json FROM msg WHERE conv = ? AND reply_to = ?', [key, id]);
    for (final row in rows.toList()) {
      final m = _decodeMsg(row['json']);
      final r = m?.replyTo;
      if (m == null || r == null) continue;
      if (!hidden && _isFinal(r)) continue;
      _putMsg(db, key, m.copyWith(replyTo: _preview(r, hidden: hidden)));
    }
    db.execute(
        'UPDATE meta SET pin = NULL, pin_id = NULL WHERE conv = ? AND pin_id = ?',
        [key, id]);
  }

  ConversationMeta? _readMeta(Database db, String key) {
    final rows =
        db.select('SELECT json, pin FROM meta WHERE conv = ?', [key]);
    if (rows.isEmpty) return null;
    try {
      final m = (jsonDecode(rows.first['json'] as String) as Map)
          .cast<String, Object?>();
      final pin = rows.first['pin'];
      m['pin'] = pin == null ? null : jsonDecode(pin as String);
      return ConversationMeta.fromJson(m);
    } catch (_) {
      return null;
    }
  }

  void _writeMeta(Database db, String key, ConversationMeta m, Set<String> tombs,
      Set<String> hidden) {
    var pin = m.pin;
    if (pin != null &&
        (tombs.contains(pin.message.id) || hidden.contains(pin.message.id))) {
      pin = null;
    }
    final json = m.toJson()..remove('pin');
    db.execute(
        'INSERT OR REPLACE INTO meta(conv, json, pin, pin_id) VALUES (?,?,?,?)', [
      key,
      jsonEncode(json),
      pin == null ? null : jsonEncode(pin.toJson()),
      pin?.message.id,
    ]);
  }

  ConversationMeta _rewriteMeta(ConversationMeta meta, DeletedAccountRewrite d) {
    final pin = meta.pin;
    ChatPin? newPin = pin;
    if (pin != null) {
      newPin =
          pin.withMessage(pin.message.rewriteDeletedAccount(d.userId, d.name));
      if (pin.pinnedByUserId == d.userId) newPin = newPin.withoutPinner();
    }
    return ConversationMeta(
      syncedRev: meta.syncedRev,
      pinRev: meta.pinRev,
      myReadSeq: meta.myReadSeq,
      othersReadSeq: meta.othersReadSeq,
      lastSeq: meta.lastSeq,
      unread: meta.unread,
      canPost: meta.canPost,
      canModerate: meta.canModerate,
      readOnlyReason: meta.readOnlyReason,
      pin: newPin,
      members: [
        for (final m in meta.members)
          if (m.userId != d.userId) m
      ],
      hasMoreHistory: meta.hasMoreHistory,
    );
  }

  @override
  Future<void> reset(ConversationRef ref) => _withDb((db) {
        _tx(db, () {
          db.execute('DELETE FROM msg WHERE conv = ?', [ref.key]);
          db.execute('DELETE FROM meta WHERE conv = ?', [ref.key]);
        });
        _requestCheckpoint();
      });

  @override
  Future<void> wipeConversation(ConversationRef ref) => _withDb((db) {
        _tx(db, () => db.execute('DELETE FROM conv WHERE key = ?', [ref.key]));
        _requestCheckpoint();
      });

  @override
  Future<void> wipeAll() => _run(() async {
        _closeDb();
        _checkpointDue = false;
        // The key goes first: without it whatever file survives is noise. Then
        // every file is attempted even if one fails; the failure is reported
        // at the end and remembered for the next start.
        var failed = false;
        try {
          await keys.delete(keyName);
        } catch (_) {
          failed = true;
        }
        Directory? dir;
        try {
          dir = await directory();
          for (final s in _suffixes) {
            if (!_remove(await _file(s), deleteFile)) failed = true;
          }
        } catch (_) {
          failed = true;
        }
        if (failed) {
          if (dir != null) {
            await _writePending(dir, keys, {tagFor(userId)});
          } else {
            try {
              await keys.write(_pendingKeyName, tagFor(userId));
            } catch (_) {}
          }
          throw const ChatStoreException('wipe_incomplete');
        }
      });

  void _closeDb() {
    _checkpointTimer?.cancel();
    _checkpointTimer = null;
    final db = _db;
    _db = null;
    db?.close();
  }

  /// Closes the connection (data stays). The store is unusable afterwards.
  Future<void> close() => _run(() {
        _closed = true;
        _closeDb();
      });
}

class _Unreadable implements Exception {
  _Unreadable([this.code = 'unreadable_reset']);
  final String code;
}
