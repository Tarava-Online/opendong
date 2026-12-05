import 'dart:io';
import 'dart:typed_data';

import 'package:dongino/chat/store/encrypted_chat_store.dart';
import 'package:sqlite3/sqlite3.dart';

import '../../helpers/fakes.dart';

/// A throw-away directory, deleted by [dispose].
class TempDir {
  TempDir() : dir = Directory.systemTemp.createTempSync('dongino_chat_store_');
  final Directory dir;
  void dispose() {
    if (dir.existsSync()) dir.deleteSync(recursive: true);
  }

  String get path => dir.path;
  File file(String name) => File('${dir.path}${Platform.pathSeparator}$name');
}

/// The user most tests sign in as.
const testUser = 'user-a';
final testKeyName = EncryptedChatStore.keyNameFor(testUser);

EncryptedChatStore makeStore(
  TempDir tmp,
  MemoryKeyValueStore keys, {
  String userId = testUser,
  List<ChatStoreMigration>? migrations,
  List<String>? events,
  void Function(File file)? deleteFile,
  Duration checkpointRetry = const Duration(seconds: 5),
}) =>
    EncryptedChatStore(
      userId: userId,
      directory: () async => tmp.dir,
      keys: keys,
      migrations: migrations,
      onEvent: events?.add,
      deleteFile: deleteFile,
      checkpointRetry: checkpointRetry,
    );

File dbFile(TempDir t, [String suffix = '', String userId = testUser]) =>
    t.file('${EncryptedChatStore.fileNameFor(userId)}$suffix');

/// Opens [path] with the raw hex [key] (the way the store does).
Database openKeyed(String path, String key) {
  final db = sqlite3.open(path);
  db.execute("PRAGMA key = \"x'$key'\"");
  return db;
}

/// What a forensic reader WITH the key sees: every page of the database file
/// and every frame of the `-wal` (old frames included), decrypted and
/// concatenated.
///
/// Pure Dart, written from SQLite3 Multiple Ciphers' chacha20 page format (the
/// vendored `cipher_chacha20.c`, non legacy, raw 256-bit key so no key
/// derivation): the last 32 bytes of a page are a 16 byte nonce and a 16 byte
/// Poly1305 tag; the counter is the last 4 nonce bytes (LE) xor the page
/// number; the first ChaCha20 block is the one-time Poly1305 key, the page body
/// is XORed with the key stream from counter + 1; page 1 leaves its first 24
/// bytes alone (salt + header fields).
///
/// Why not SQLite itself: `PRAGMA rekey = ''` rewrites the file and scrubs the
/// free space (checked: it removes residue that plain SQLite leaves), and
/// sqlite3mc refuses backup from an encrypted to a plain database. Either would
/// make every "no residue" check vacuous.
Future<Uint8List> decryptedImage(TempDir t, String keyHex) async {
  final key = Uint8List.fromList([
    for (var i = 0; i < 64; i += 2) int.parse(keyHex.substring(i, i + 2), radix: 16)
  ]);
  final out = BytesBuilder();
  final db = dbFile(t).readAsBytesSync();
  final pageSize = _pageSize(db);
  for (var i = 0; i + pageSize <= db.length; i += pageSize) {
    out.add(_decryptPage(Uint8List.sublistView(db, i, i + pageSize), i ~/ pageSize + 1, key));
  }
  final walFile = dbFile(t, '-wal');
  if (walFile.existsSync()) {
    final wal = walFile.readAsBytesSync();
    // 32 byte header, then frames of a 24 byte header and one page.
    for (var i = 32; i + 24 + pageSize <= wal.length; i += 24 + pageSize) {
      final pgno = ByteData.sublistView(wal, i, i + 4).getUint32(0);
      if (pgno == 0) continue;
      out.add(_decryptPage(
          Uint8List.sublistView(wal, i + 24, i + 24 + pageSize), pgno, key));
    }
  }
  final all = out.toBytes();
  // Sanity: the schema text on page 1 only appears if the decryption is right,
  // so a broken decryptor can never make a "not found" check pass.
  if (db.isNotEmpty && !containsBytes(all, 'CREATE TABLE')) {
    throw StateError('decryptor is wrong: the schema does not decrypt');
  }
  return all;
}

int _pageSize(Uint8List db) {
  // Bytes 16-17 stay plain (offset 24 rule), big endian, 1 means 65536.
  final v = (db[16] << 8) | db[17];
  return v == 1 ? 65536 : v;
}

Uint8List _decryptPage(Uint8List page, int pageNo, Uint8List key) {
  final n = page.length - 32;
  final nonce = Uint8List.sublistView(page, n, n + 12);
  final counter =
      (ByteData.sublistView(page, n + 12, n + 16).getUint32(0, Endian.little) ^
              pageNo) &
          0xFFFFFFFF;
  final offset = pageNo == 1 ? 24 : 0;
  // One-time keys: block `counter` of (key, nonce); bytes 0-31 are the Poly1305
  // key (unused here), bytes 32-63 the page key.
  final otk = _chacha20(key, nonce, counter, 64);
  final pageKey = Uint8List.sublistView(otk, 32, 64);
  final stream =
      _chacha20(pageKey, nonce, (counter + 1) & 0xFFFFFFFF, n - offset);
  final plain = Uint8List.fromList(page);
  for (var i = 0; i < stream.length; i++) {
    plain[offset + i] ^= stream[i];
  }
  return plain;
}

/// IETF ChaCha20 key stream (32-bit counter, 96-bit nonce).
Uint8List _chacha20(Uint8List key, Uint8List nonce, int counter, int length) {
  final out = Uint8List(length);
  final kd = ByteData.sublistView(key);
  final nd = ByteData.sublistView(nonce);
  final state = Uint32List(16)
    ..[0] = 0x61707865
    ..[1] = 0x3320646e
    ..[2] = 0x79622d32
    ..[3] = 0x6b206574;
  for (var i = 0; i < 8; i++) {
    state[4 + i] = kd.getUint32(i * 4, Endian.little);
  }
  for (var i = 0; i < 3; i++) {
    state[13 + i] = nd.getUint32(i * 4, Endian.little);
  }
  var c = counter;
  for (var pos = 0; pos < length; pos += 64) {
    state[12] = c;
    final x = Uint32List.fromList(state);
    for (var r = 0; r < 10; r++) {
      _qr(x, 0, 4, 8, 12);
      _qr(x, 1, 5, 9, 13);
      _qr(x, 2, 6, 10, 14);
      _qr(x, 3, 7, 11, 15);
      _qr(x, 0, 5, 10, 15);
      _qr(x, 1, 6, 11, 12);
      _qr(x, 2, 7, 8, 13);
      _qr(x, 3, 4, 9, 14);
    }
    for (var i = 0; i < 16; i++) {
      final w = (x[i] + state[i]) & 0xFFFFFFFF;
      for (var b = 0; b < 4; b++) {
        final idx = pos + i * 4 + b;
        if (idx < length) out[idx] = (w >> (8 * b)) & 0xFF;
      }
    }
    c = (c + 1) & 0xFFFFFFFF;
  }
  return out;
}

int _rotl(int v, int n) => ((v << n) | (v >> (32 - n))) & 0xFFFFFFFF;

void _qr(Uint32List x, int a, int b, int c, int d) {
  x[a] += x[b];
  x[d] = _rotl(x[d] ^ x[a], 16);
  x[c] += x[d];
  x[b] = _rotl(x[b] ^ x[c], 12);
  x[a] += x[b];
  x[d] = _rotl(x[d] ^ x[a], 8);
  x[c] += x[d];
  x[b] = _rotl(x[b] ^ x[c], 7);
}

bool containsBytes(Uint8List haystack, String needle) {
  final n = needle.codeUnits;
  outer:
  for (var i = 0; i <= haystack.length - n.length; i++) {
    for (var j = 0; j < n.length; j++) {
      if (haystack[i + j] != n[j]) continue outer;
    }
    return true;
  }
  return false;
}
