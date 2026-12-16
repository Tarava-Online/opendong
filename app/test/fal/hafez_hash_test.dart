import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';

/// SHA-256 of the compact JSON of `[[number, verses], ...]` of the checked
/// edition, computed from the file before any `meaning` was added. A verse
/// must never change: if this fails, the poem text was edited.
const _versesSha256 =
    '6ab2546057850077120b3aeedf4805909bd458d3bb95ae4e618c0c4ffc5991ff';

void main() {
  final raw = File('assets/fal/hafez.json').readAsStringSync();
  final data = jsonDecode(raw) as Map<String, Object?>;
  final poems = (data['poems']! as List).cast<Map<String, Object?>>();

  test('the verses are the checked edition, byte for byte', () {
    final canonical = jsonEncode([
      for (final p in poems) [p['number'], p['verses']],
    ]);
    expect(sha256.convert(utf8.encode(canonical)).toString(), _versesSha256);
  });

  test('every poem has the expected shape', () {
    expect(poems, hasLength(110));
    expect({for (final p in poems) p['id']}, hasLength(110));
    for (final p in poems) {
      expect(p.keys.toSet(), {'id', 'number', 'verses', 'meaning'});
      final verses = p['verses']! as List;
      expect(verses, isNotEmpty);
      for (final v in verses) {
        expect(v, isA<List>());
        expect(v as List, hasLength(2));
      }
    }
  });

  test('every meaning is two or three short sentences', () {
    final banned = {
      'خدا', 'مرگ', 'پول', 'ثروت', 'بارداری', 'ازدواج', 'سیاست', //
      'دولت', 'بیمار', 'درمان', 'تومان',
    };
    final ends = RegExp(r'[.!؟]');
    final digits = RegExp(r'[0-9۰-۹]');
    final words = RegExp(r'[\s.،!؟«»؛:]+');
    for (final p in poems) {
      final meaning = p['meaning']! as String;
      final sentences = ends.allMatches(meaning).length;
      expect(sentences, inInclusiveRange(2, 3), reason: '${p['id']}');
      expect(meaning.length, inInclusiveRange(60, 260), reason: '${p['id']}');
      expect(digits.hasMatch(meaning), isFalse, reason: '${p['id']}');
      for (final word in meaning.split(words)) {
        expect(banned.contains(word), isFalse, reason: '${p['id']} $word');
      }
    }
  });

  test('no two meanings are the same', () {
    expect({for (final p in poems) p['meaning']}, hasLength(poems.length));
  });
}
