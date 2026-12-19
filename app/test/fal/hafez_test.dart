import 'dart:io';

import 'package:dongino/features/fal/hafez.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _raw = '''
{"source": "x", "poems": [
 {"id": "hafez-1", "number": 1,
  "verses": [["a1", "b1"], ["a2\\nmore", "b2"]],
  "meaning": "یک. دو."}
]}''';

const _rich = '''
{"source": "x", "summary_source": "y", "poems": [
 {"id": "hafez-1", "number": 1,
  "verses": [["a1", "b1"], ["a2", "b2"]],
  "meaning": "یک. دو.",
  "summary": "خلاصه", "summary_by": "users", "source_url": "/hafez/ghazal/sh1",
  "couplets": ["م۱", "م۲"], "couplets_by": ["ai", "users"]}
]}''';

void main() {
  test('parses poems, verses and the meaning', () {
    final poems = parseHafez(_raw);
    expect(poems, hasLength(1));
    final poem = poems.single;
    expect(poem.id, 'hafez-1');
    expect(poem.number, 1);
    expect(poem.verses, hasLength(2));
    expect(poem.verses.first.first, 'a1');
    expect(poem.verses.first.second, 'b1');
    expect(poem.meaning, 'یک. دو.');
  });

  test('a hemistich that breaks over two lines becomes one line', () {
    final poem = parseHafez(_raw).single;
    expect(poem.verses[1].first, 'a2 more');
  });

  test('a poem without the new keys has none of them', () {
    final poem = parseHafez(_raw).single;
    expect(poem.summary, isNull);
    expect(poem.coupletMeanings, isNull);
    expect(poem.coupletsByAi, isNull);
    expect(poem.sourceUrl, isNull);
  });

  test('reads the summary, the couplet meanings and who wrote them', () {
    final poem = parseHafez(_rich).single;
    expect(poem.summary, 'خلاصه');
    expect(poem.summaryByAi, isFalse);
    expect(poem.coupletMeanings, ['م۱', 'م۲']);
    expect(poem.coupletsByAi, [true, false]);
    expect(poem.sourceUrl, '/hafez/ghazal/sh1');
  });

  test('couplet meanings of the wrong length are dropped', () {
    final poem = parseHafez(
      _rich.replaceAll('["م۱", "م۲"]', '["م۱"]'),
    ).single;
    expect(poem.coupletMeanings, isNull);
    expect(poem.coupletsByAi, isNull);
    expect(poem.summary, 'خلاصه');
  });

  test('a summary by an unknown writer is called AI, a missing one is none', () {
    final poem = parseHafez(
      _rich.replaceAll('"summary_by": "users", ', ''),
    ).single;
    expect(poem.summaryByAi, isTrue);
    final bare = parseHafez(_raw).single;
    expect(bare.summary, isNull);
  });

  test('a malformed file is a FormatException', () {
    expect(() => parseHafez('not json'), throwsFormatException);
    expect(() => parseHafez('{"poems": [{"id": 1}]}'), throwsFormatException);
    expect(() => parseHafez('[]'), throwsFormatException);
  });

  test('the bundled file parses, in the order of the edition', () {
    final poems = parseHafez(File('assets/fal/hafez.json').readAsStringSync());
    expect(poems, hasLength(110));
    expect(poems.first.number, 1);
    expect(poems.first.verses, hasLength(7));
    for (final poem in poems) {
      expect(poem.verses, isNotEmpty);
      expect(poem.meaning, isNotEmpty);
    }
  });

  testWidgets('the book is declared and comes out of the app bundle', (
    tester,
  ) async {
    expect(
      File('pubspec.yaml').readAsStringSync(),
      contains('- assets/fal/hafez.json'),
    );
    expect(
      File('pubspec.yaml').readAsStringSync(),
      contains('- assets/fal/frame.webp'),
    );
    final raw = await tester.runAsync(
      () => rootBundle.loadString('assets/fal/hafez.json'),
    );
    expect(parseHafez(raw!), hasLength(110));
    final frame = await tester.runAsync(
      () => rootBundle.load('assets/fal/frame.webp'),
    );
    expect(frame!.lengthInBytes, greaterThan(10000));
  });

  group('falShareText', () {
    final poem = parseHafez(_raw).single;

    test('heading, verses and the meaning, each on its own line', () {
      final text = falShareText(heading: 'فال حافظ، غزل ۱', poem: poem);
      expect(
        text,
        'فال حافظ، غزل ۱\n\na1\nb1\n\na2 more\nb2\n\nیک. دو.',
      );
    });

    test('says who it is for under the heading', () {
      final text = falShareText(
        heading: 'فال حافظ، غزل ۱',
        forLine: 'فال برای رضا',
        poem: poem,
      );
      expect(text.split('\n').take(2), ['فال حافظ، غزل ۱', 'فال برای رضا']);
    });
  });
}
