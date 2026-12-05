import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:sqlite3/sqlite3.dart';

import 'support.dart';

/// The library the hook builds must be SQLite3 Multiple Ciphers with the
/// settings the store relies on.
void main() {
  late TempDir tmp;
  setUp(() => tmp = TempDir());
  tearDown(() => tmp.dispose());

  const key =
      '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff';

  test('PRAGMA cipher is present and the default cipher is chacha20', () {
    final db = openKeyed(dbFile(tmp).path, key);
    final c = db.select('PRAGMA cipher');
    expect(c, isNotEmpty);
    expect('${c.first.columnAt(0)}'.toLowerCase(), 'chacha20');
    db.close();
  });

  test('FTS5 is not compiled in: no full text shadow tables can exist', () {
    final db = sqlite3.openInMemory();
    final r = db.select("SELECT sqlite_compileoption_used('ENABLE_FTS5')");
    expect(r.first.columnAt(0), 0);
    expect(() => db.execute('CREATE VIRTUAL TABLE f USING fts5(x)'),
        throwsA(isA<SqliteException>()));
    db.close();
  });

  test('the file on disk is not plain SQLite', () {
    final path = dbFile(tmp).path;
    final db = openKeyed(path, key);
    db.execute('CREATE TABLE t(x TEXT)');
    db.execute("INSERT INTO t VALUES ('PLAIN-MARKER-XYZ')");
    db.close();
    final bytes = File(path).readAsBytesSync();
    expect(containsBytes(bytes, 'SQLite format 3'), isFalse);
    expect(containsBytes(bytes, 'PLAIN-MARKER-XYZ'), isFalse);
  });

  test('a wrong key fails on the first read, not on PRAGMA key (error 26)', () {
    final path = dbFile(tmp).path;
    final db = openKeyed(path, key);
    db.execute('CREATE TABLE t(x TEXT)');
    db.close();
    final wrong = openKeyed(path, 'ff' * 32);
    expect(
      () => wrong.select('SELECT count(*) FROM sqlite_master'),
      throwsA(isA<SqliteException>()
          .having((e) => e.resultCode, 'resultCode', 26)),
    );
    wrong.close();
  });
}
