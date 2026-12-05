import 'package:flutter_test/flutter_test.dart';

import 'support.dart';

/// The erasure checks are only worth something if the test decryptor really
/// reads the encrypted files, db pages and WAL frames alike.
void main() {
  const key =
      '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff';
  late TempDir tmp;
  setUp(() => tmp = TempDir());
  tearDown(() => tmp.dispose());

  test('the test decryptor reads WAL frames and then the db pages', () async {
    final db = openKeyed(dbFile(tmp).path, key);
    db.execute('PRAGMA journal_mode = WAL');
    db.execute('CREATE TABLE t(id TEXT PRIMARY KEY, body TEXT)');
    db.execute("INSERT INTO t VALUES ('k', 'IN-WAL-ONLY-MARKER')");
    expect(dbFile(tmp, '-wal').lengthSync(), greaterThan(0));
    var image = await decryptedImage(tmp, key);
    expect(containsBytes(image, 'IN-WAL-ONLY-MARKER'), isTrue);
    db.execute('PRAGMA wal_checkpoint(TRUNCATE)');
    expect(dbFile(tmp, '-wal').lengthSync(), 0);
    image = await decryptedImage(tmp, key);
    expect(containsBytes(image, 'IN-WAL-ONLY-MARKER'), isTrue,
        reason: 'now it is in the database file');
    db.close();
  });

  test('the decryptor refuses a wrong key instead of passing vacuously',
      () async {
    final db = openKeyed(dbFile(tmp).path, key);
    db.execute('CREATE TABLE t(x TEXT)');
    db.close();
    await expectLater(decryptedImage(tmp, 'ee' * 32), throwsStateError);
  });
}
