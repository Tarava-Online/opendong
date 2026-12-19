import 'package:dongino/features/fal/fal_frame.dart';
import 'package:dongino/features/fal/fal_share.dart';
import 'package:dongino/features/fal/hafez.dart';
import 'package:dongino/features/fal/iraj_share.dart';
import 'package:dongino/games/iraj_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// An invented Persian line of exactly [n] characters.
String line(int n, [int seed = 0]) {
  const words = [
    'دل',
    'من',
    'همچو',
    'شمع',
    'سوزان',
    'بود',
    'که',
    'یار',
    'آمد',
    'از',
    'راه',
    'دور',
    'بر',
    'لب',
    'جام',
    'شراب',
  ];
  var s = '';
  var i = seed;
  while (true) {
    final next = s.isEmpty ? words[i % 16] : '$s ${words[i % 16]}';
    if (next.length > n) break;
    s = next;
    i++;
  }
  while (s.length < n) {
    s += 'ا';
  }
  return s;
}

FalPoem falPoem(List<int> lengths) => FalPoem(
  id: 'fit',
  number: 1,
  verses: [
    for (var i = 0; i + 1 < lengths.length; i += 2)
      (first: line(lengths[i], i), second: line(lengths[i + 1], i + 5)),
  ],
  meaning: 'برداشت',
);

IrajPoem irajPoem(List<int> lengths) => IrajPoem.fromJson({
  'id': 'fit',
  'title': 'عنوان',
  'form': 'masnavi',
  'lines': [for (var i = 0; i < lengths.length; i++) line(lengths[i], i)],
  'positions': [for (var i = 0; i < lengths.length; i++) i.isEven ? 0 : 1],
});

Future<void> pumpAt(WidgetTester tester, double width, Widget child) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = Size(width, 1600);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      home: Directionality(
        textDirection: TextDirection.rtl,
        child: Scaffold(
          body: SingleChildScrollView(
            child: FalFrame(sidePadding: falPoemSidePadding, child: child),
          ),
        ),
      ),
    ),
  );
}

/// The font size and the number of lines of the text [t] on the screen.
({double size, int lines}) shape(WidgetTester tester, String t) {
  final text = tester.widget<Text>(find.text(t));
  final size = text.style!.fontSize!;
  final height = tester.getSize(find.text(t)).height;
  return (size: size, lines: (height / (size * 1.95)).round());
}

void main() {
  // The flutter test font is a box font; the real widths need the real font.
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    final loader = FontLoader('Vazirmatn')
      ..addFont(rootBundle.load('assets/fonts/Vazirmatn-SemiBold.ttf'));
    await loader.load();
  });

  for (final width in [360.0, 412.0]) {
    group('at $width dp wide, text scale 1', () {
      testWidgets('Hafez lines of 38 and 45 characters stay on one line', (
        tester,
      ) async {
        final poem = falPoem([38, 45, 45, 38]);
        await pumpAt(tester, width, FalVerses(poem: poem, fontSize: 16));
        final sizes = <double>{};
        for (final v in poem.verses) {
          for (final t in [v.first, v.second]) {
            final s = shape(tester, t);
            expect(s.lines, 1, reason: t);
            sizes.add(s.size);
          }
        }
        expect(sizes, hasLength(1));
        expect(sizes.single, inInclusiveRange(13, 16));
      });

      testWidgets('Hafez: a line of 56 wraps alone, the size is shared', (
        tester,
      ) async {
        final poem = falPoem([38, 56, 45, 28]);
        await pumpAt(tester, width, FalVerses(poem: poem, fontSize: 16));
        final v = poem.verses;
        final long = shape(tester, v[0].second);
        final others = [
          shape(tester, v[0].first),
          shape(tester, v[1].first),
          shape(tester, v[1].second),
        ];
        expect(long.lines, greaterThan(1));
        for (final o in others) {
          expect(o.lines, 1);
          expect(o.size, long.size);
        }
        expect(long.size, inInclusiveRange(13, 16));
      });

      testWidgets('Iraj lines of 38 and 45 characters stay on one line', (
        tester,
      ) async {
        final poem = irajPoem([38, 45, 45, 38, 20, 28]);
        await pumpAt(tester, width, IrajVerses(blocks: poem.blocks, fontSize: 16));
        final sizes = <double>{};
        for (final l in poem.lines) {
          final s = shape(tester, l);
          expect(s.lines, 1, reason: l);
          sizes.add(s.size);
        }
        expect(sizes, hasLength(1));
      });

      testWidgets('Iraj: a line of 56 wraps alone, the size is shared', (
        tester,
      ) async {
        final poem = irajPoem([38, 56, 45, 28]);
        await pumpAt(tester, width, IrajVerses(blocks: poem.blocks, fontSize: 16));
        final shapes = [for (final l in poem.lines) shape(tester, l)];
        expect(shapes[1].lines, greaterThan(1));
        for (final i in [0, 2, 3]) {
          expect(shapes[i].lines, 1);
        }
        expect({for (final s in shapes) s.size}, hasLength(1));
      });
    });
  }

  testWidgets('short lines keep the full size 16', (tester) async {
    final poem = falPoem([20, 28, 20, 28]);
    await pumpAt(tester, 412, FalVerses(poem: poem, fontSize: 16));
    expect(shape(tester, poem.verses.first.first).size, 16);
  });

  testWidgets('a line that does not fit even at 13 wraps at 13', (
    tester,
  ) async {
    // 45 characters of wide letters at a width where 13 cannot hold them.
    final poem = falPoem([45, 45]);
    await pumpAt(tester, 200, FalVerses(poem: poem, fontSize: 16));
    final s = shape(tester, poem.verses.first.first);
    expect(s.size, 13);
    expect(s.lines, greaterThan(1));
  });

  testWidgets('the share cards keep 45-character lines on one line', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1200, 4000);
    addTearDown(tester.view.reset);
    final fal = falPoem([38, 45, 45, 38]);
    final iraj = irajPoem([38, 45, 45, 38]);
    Future<void> check(Widget card, List<String> texts) async {
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(body: SingleChildScrollView(child: card)),
        ),
      );
      final sizes = <double>{};
      for (final t in texts) {
        final s = shape(tester, t);
        expect(s.lines, 1, reason: t);
        sizes.add(s.size);
      }
      expect(sizes, hasLength(1));
      expect(sizes.single, inInclusiveRange(36 * 13 / 16, 36));
    }

    await check(
      FalShareCard(poem: fal, heading: 'h', meaningTitle: 'm', footer: 'f'),
      [
        for (final v in fal.verses) ...[v.first, v.second],
      ],
    );
    await check(
      IrajShareCard(poem: iraj, heading: 'h', footer: 'f'),
      iraj.lines,
    );
  });

  test('fitFalFontSize ignores lines over 45 characters', () {
    double fit(List<String> lines, double width) => fitFalFontSize(
      base: const TextStyle(fontSize: 16, fontFamily: 'Vazirmatn'),
      textScaler: TextScaler.noScaling,
      width: width,
      maxSize: 16,
      minSize: 13,
      lines: [for (final l in lines) (text: l, indented: false)],
    ).size;
    expect(fit([line(56)], 100), 16);
    expect(fit([line(20)], 2000), 16);
    expect(fit([line(45)], 10), 13);
  });
}
