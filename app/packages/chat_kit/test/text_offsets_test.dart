import 'package:chat_kit/chat_kit.dart';
import 'package:flutter/painting.dart';
import 'package:flutter_test/flutter_test.dart';

/// The worked example of ADR-0010: combining mark U+064B, emoji U+1F389
/// (surrogate pair) and ZWNJ U+200C.
const word1 = 'حتماً'; // with combining mark U+064B
const mention = '@علی';
const word2 = 'می‌آیی؟'; // with ZWNJ
const body = '$word1 \u{1F389} $mention $word2';

void main() {
  group('TextOffsets', () {
    test('the ADR example has 20 code points and a Dart length of 21', () {
      expect(TextOffsets.length(body), 20);
      expect(body.length, 21);
      expect(body.runes.length, 20);
    });

    test('code point 8 is UTF-16 index 9 (the emoji takes two units)', () {
      expect(TextOffsets.toUtf16(body, 8), 9);
      expect(TextOffsets.toCodePoints(body, 9), 8);
    });

    test('the mention @علی is offset 8, length 4 in code points', () {
      final start = body.indexOf('@');
      expect(start, 9);
      final end = start + mention.length;
      final offset = TextOffsets.toCodePoints(body, start);
      final length = TextOffsets.toCodePoints(body, end) - offset;
      expect(offset, 8);
      expect(length, 4);
      expect(TextOffsets.substring(body, 8, 4), mention);
    });

    test('every table row of the ADR maps both ways', () {
      // (code point offset, UTF-16 index)
      const rows = [
        (0, 0), (4, 4), (5, 5), (6, 6), (7, 8), (8, 9), (11, 12), (12, 13),
        (19, 20), (20, 21),
      ];
      for (final (cp, u16) in rows) {
        expect(TextOffsets.toUtf16(body, cp), u16, reason: 'cp $cp');
        expect(TextOffsets.toCodePoints(body, u16), cp, reason: 'u16 $u16');
      }
    });

    test('a UTF-16 index inside a surrogate pair counts as that code point', () {
      expect(TextOffsets.toCodePoints(body, 7), 6); // the low surrogate
    });

    test('the ZWNJ is one code point and survives substring', () {
      final word = TextOffsets.substring(body, 13, 7);
      expect(word, word2);
      expect(word.contains('‌'), isTrue);
      expect(TextOffsets.length(word2), 7);
    });

    test('combining marks are code points of their own', () {
      expect(TextOffsets.length(word1), 5);
      expect(TextOffsets.substring(body, 0, 5), word1);
    });

    test('clamps beyond the end and below zero', () {
      expect(TextOffsets.toUtf16(body, 99), body.length);
      expect(TextOffsets.toUtf16(body, -3), 0);
      expect(TextOffsets.toCodePoints(body, 99), 20);
      expect(TextOffsets.toCodePoints(body, -1), 0);
    });

    test('take cuts at code points, never inside a surrogate pair', () {
      const s = '🎉🎉🎉';
      expect(TextOffsets.take(s, 2), '🎉🎉');
      expect(TextOffsets.take('abc', 10), 'abc');
    });
  });

  group('mention spans (drawing stored mentions)', () {
    test('highlights the right characters of the ADR example', () {
      const base = TextStyle0();
      final spans = buildMentionSpans(body, const [
        Mention(userId: 'u2', offset: 8, length: 4)
      ], base.s, base.m);
      final texts = [for (final s in spans) (s as dynamic).text as String];
      expect(texts, ['$word1 \u{1F389} ', mention, ' $word2']);
      expect((spans[1] as dynamic).style, base.m);
    });

    test('ignores a range outside the body instead of throwing', () {
      const base = TextStyle0();
      final spans = buildMentionSpans('abc', const [
        Mention(userId: 'u', offset: 5, length: 4)
      ], base.s, base.m);
      expect([for (final s in spans) (s as dynamic).text], ['abc']);
    });
  });

  group('controller conversion of drafts', () {
    // Covered through the real send path in controller_outbox_test.dart; the
    // pure conversion is exercised here via MentionTracker.
    test('tracker shifts a range after an insertion before it', () {
      final t = MentionTracker()
        ..add(const MentionDraft(userId: 'u', start: 9, end: 13));
      t.update(body, 'xx$body');
      expect(t.ranges.single.start, 11);
      expect(t.ranges.single.end, 15);
    });

    test('tracker drops a range an edit touches', () {
      final t = MentionTracker()
        ..add(const MentionDraft(userId: 'u', start: 9, end: 13));
      t.update(body, body.replaceFirst('علی', 'عل'));
      expect(t.ranges, isEmpty);
    });

    test('tracker keeps a range when text is appended after it', () {
      final t = MentionTracker()
        ..add(const MentionDraft(userId: 'u', start: 0, end: 3));
      t.update('@Al', '@Al ok');
      expect(t.ranges.single.end, 3);
    });
  });
}

class TextStyle0 {
  const TextStyle0();
  TextStyle get s => const TextStyle();
  TextStyle get m => const TextStyle(fontWeight: FontWeight.bold);
}
