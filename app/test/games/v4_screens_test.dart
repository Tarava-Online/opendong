import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:dongino/features/games/end_screen.dart';
import 'package:dongino/features/games/esm_famil_screen.dart';
import 'package:dongino/features/games/game_pieces.dart';
import 'package:dongino/features/games/game_style.dart';
import 'package:dongino/features/games/pantomime_screen.dart';
import 'package:dongino/features/games/results_charts.dart';
import 'package:dongino/features/games/results_share.dart';
import 'package:dongino/features/fal/fal_share.dart';
import 'package:dongino/features/groups/group_services.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/theme/app_colors.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';
import 'games_pump.dart';

double contrast(Color a, Color b) {
  final la = a.computeLuminance();
  final lb = b.computeLuminance();
  return (math.max(la, lb) + 0.05) / (math.min(la, lb) + 0.05);
}

Color _cardOf(ColorScheme s) => cardColor(s);

/// The test font is as wide as it is tall, so a pill is compared with its own
/// label, not with the screen: it may be no wider than the label, its icon and
/// its padding (a stretched bar would be wider by far).
void expectHugsContent(WidgetTester tester, Key key) {
  final button = find.byKey(key);
  final label = find.descendant(of: button, matching: find.byType(Text));
  final b = tester.getSize(button).width;
  final t = tester.getSize(label.first).width;
  expect(b, lessThanOrEqualTo(t + 56 + 40 + 1), reason: '$key is $b, text $t');
  expect(b, lessThanOrEqualTo(360), reason: '$key is wider than the screen');
}

// --- fixtures -------------------------------------------------------------

Map<String, Object?> _ptView(String phase, {bool secret = false}) => {
  'phase': phase,
  'round': 2,
  'rounds': 5,
  'team': 0,
  'actor_id': 'p1',
  'secret': secret
      ? {'player_id': 'p1', 'text': 'مادر', 'category': 'film'}
      : null,
  'team_scores': [2, 3],
  'words_done': 0,
  'word': null,
  'objection': null,
  'objections_left': [1, 1],
  'vote': {'yes': 0, 'no': 0, 'voters': 3, 'mine': <String, Object?>{}},
  'last': null,
  'choices': null,
  'category': 'فیلم',
  'points': 30,
};

Room _ptRoom(
  Map<String, Object?> view, {
  List<String> mine = const ['p1'],
  int? deadline,
}) => parseRoom(
  roomJson(
    game: 'pantomime',
    mine: mine,
    deadline: deadline,
    view: view,
    players: [
      playerJson('p1', name: 'علی', team: 0),
      playerJson('p2', name: 'رضا', team: 1),
      playerJson('p3', name: 'سارا', team: 0),
    ],
  ),
);

Map<String, Object?> _efView() => {
  'phase': 'write',
  'round': 2,
  'rounds': 6,
  'letter': 'ب',
  'columns': ['name', 'family', 'city'],
  'submitted': <String>[],
  'my_answers': {
    'p1': {'name': 'بهرام'},
  },
  'sheet': null,
};

Room _efRoom({int? deadline}) => parseRoom(
  roomJson(
    game: 'esm_famil',
    deadline: deadline,
    view: _efView(),
    players: [playerJson('p1', name: 'علی'), playerJson('p2', name: 'رضا')],
  ),
);

/// Four players, truths and dares: Sara wins with 12 points.
Room _results({bool host = true}) => parseRoom(
  roomJson(
    game: 'truth_dare',
    status: 'finished',
    isHost: host,
    players: [
      playerJson('p1', name: 'سارا', score: 12),
      playerJson('p2', name: 'مینا', score: 9),
      playerJson('p3', name: 'علی', score: 7),
      playerJson('p4', name: 'رضا', score: 4),
    ],
    view: {
      'phase': 'finished',
      'player_id': 'p1',
      'card': null,
      'cards_left': 0,
      'passes_left': 0,
      'vote': {'yes': 0, 'no': 0, 'voters': 2, 'mine': <String, Object?>{}},
      'results': [
        for (final (i, r) in [
          ('p1', 12, 5, 7),
          ('p2', 9, 6, 3),
          ('p3', 7, 4, 3),
          ('p4', 4, 1, 3),
        ].indexed)
          {
            'player_id': r.$1,
            'score': r.$2,
            'rank': i + 1,
            'stats': {'truths': r.$3, 'dares': r.$4},
            'parts': [
              {'key': 'truths', 'count': r.$3, 'points': r.$3},
              {'key': 'dares', 'count': r.$4, 'points': r.$4 * 2},
            ],
          },
      ],
      'awards': [
        {'key': 'bravest', 'player_id': 'p1', 'value': 7},
        {'key': 'most_honest', 'player_id': 'p2', 'value': 6},
      ],
    },
  ),
);

Future<void> _pumpEnd(
  WidgetTester tester,
  Room room, {
  bool reduceMotion = false,
  Brightness brightness = Brightness.light,
  List<Override> overrides = const [],
}) async {
  final rig = GameRig();
  final end = EndView(room: room, controller: rig.controller, onBack: () {});
  await pumpGame(
    tester,
    reduceMotion
        ? Builder(
            builder: (context) => MediaQuery(
              data: MediaQuery.of(context).copyWith(disableAnimations: true),
              child: end,
            ),
          )
        : end,
    brightness: brightness,
    overrides: [...overrides],
  );
}

void main() {
  group('the palettes', () {
    test('every game has a palette with the owner colours', () {
      expect(GamePalette.ids, hasLength(5));
      final light = {for (final id in GamePalette.ids) id: GamePalette.of(id, Brightness.light)};
      expect(light[GameIds.pantomime]!.ink, const Color(0xFF1B3434));
      expect(light[GameIds.pantomime]!.accent, const Color(0xFFE8B931));
      expect(light[GameIds.pantomime]!.second, const Color(0xFF432A1E));
      expect(light[GameIds.esmFamil]!.second, const Color(0xFF2F3E7A));
      expect(light[GameIds.esmFamil]!.accent, const Color(0xFFC9A227));
      expect(light[GamePalette.results]!.second, const Color(0xFF3B1E3F));
      expect(light[GamePalette.results]!.series.last, const Color(0xFFD9A38F));
      expect(light[GameIds.truthDare]!.ink, const Color(0xFF3B1E3F));
      expect(light[GameIds.truthDare]!.accent, const Color(0xFFD9A38F));
      expect(light[GameIds.chance]!.accent, const Color(0xFFC9A227));
      expect(light[GameIds.chance]!.second, const Color(0xFF8E1630));
    });

    test('the text colours keep a contrast of 4.5 in both themes', () {
      for (final brightness in Brightness.values) {
        final scheme = brightness == Brightness.dark
            ? AppColors.dark
            : AppColors.light;
        for (final id in GamePalette.ids) {
          final t = GamePalette.of(id, brightness);
          final tag = '$id $brightness';
          for (final bg in [scheme.surface, _cardOf(scheme)]) {
            expect(contrast(t.ink, bg), greaterThanOrEqualTo(4.5), reason: '$tag ink');
            expect(contrast(t.second, bg), greaterThanOrEqualTo(4.5), reason: '$tag second');
            // The bars of the results are graphics, not text.
            if (id == GamePalette.results) {
              for (final s in t.series) {
                expect(contrast(s, bg), greaterThanOrEqualTo(2.0), reason: '$tag series $s');
              }
            }
          }
          expect(contrast(t.onInk, t.ink), greaterThanOrEqualTo(4.5), reason: '$tag onInk');
          expect(
            contrast(t.onAccentSoft, t.accentSoft),
            greaterThanOrEqualTo(4.5),
            reason: '$tag chip',
          );
          expect(
            contrast(GamePalette.onAccent, t.accent),
            greaterThanOrEqualTo(4.5),
            reason: '$tag badge',
          );
        }
      }
    });

    test('dark variants are not the light hexes', () {
      for (final id in GamePalette.ids) {
        expect(
          GamePalette.of(id, Brightness.dark).ink,
          isNot(GamePalette.of(id, Brightness.light).ink),
          reason: id,
        );
      }
    });
  });

  group('no traffic-light colours on the restyled screens', () {
    test('the sources do not use GameColors emerald, mint, orange, peach', () {
      const files = [
        'pantomime_screen.dart',
        'esm_famil_screen.dart',
        'end_screen.dart',
        'results_charts.dart',
        'results_share.dart',
        'game_pieces.dart',
      ];
      final bad = RegExp(
        r'GameColors\.(emerald|mint|orange|peach)|Colors\.(green|orange)',
      );
      for (final f in files) {
        final source = File('lib/features/games/$f').readAsStringSync();
        expect(bad.hasMatch(source), isFalse, reason: f);
      }
    });
  });

  for (final brightness in Brightness.values) {
    group('pantomime and esm-famil, $brightness', () {
      testWidgets('pantomime pills are as wide as their text', (tester) async {
        await pumpGame(
          tester,
          PantomimeScreen(
            room: _ptRoom(_ptView('acting'), mine: ['p2'], deadline: fixtureNow + 60000),
            controller: GameRig().controller,
          ),
          brightness: brightness,
        );
        for (final k in ['pt-correct', 'pt-foul']) {
          expectHugsContent(tester, Key(k));
        }
        // The main pill is short: «گفتند!» is nowhere near the whole width.
        expect(
          tester.getSize(find.byKey(const Key('pt-correct'))).width,
          lessThan(360 - 32),
        );
      });

      testWidgets('the actor skip pill is not a bar either', (tester) async {
        await pumpGame(
          tester,
          PantomimeScreen(
            room: _ptRoom(_ptView('acting', secret: true), deadline: fixtureNow + 60000),
            controller: GameRig().controller,
          ),
          brightness: brightness,
        );
        expectHugsContent(tester, const Key('pt-skip'));
        expect(find.byKey(const Key('pt-only-actor')), findsOneWidget);
        expect(find.byKey(const Key('pt-category')), findsOneWidget);
        expect(find.byKey(const Key('pt-round')), findsOneWidget);
      });

      testWidgets('the word and the timer are readable', (tester) async {
        await pumpGame(
          tester,
          PantomimeScreen(
            room: _ptRoom(_ptView('acting', secret: true), deadline: fixtureNow + 60000),
            controller: GameRig().controller,
          ),
          brightness: brightness,
        );
        final scheme = Theme.of(tester.element(find.byKey(const Key('secret-card')))).colorScheme;
        final ring = tester.widget<Text>(find.byKey(const Key('countdown'))).style!.color!;
        expect(contrast(ring, scheme.surface), greaterThanOrEqualTo(4.5));
        final gesture = await tester.startGesture(
          tester.getCenter(find.byKey(const Key('secret-card'))),
        );
        await tester.pump();
        final word = tester.widget<Text>(find.byKey(const Key('secret-text'))).style!.color!;
        final card =
            (tester.widget<Container>(find.byKey(const Key('secret-card'))).decoration!
                    as BoxDecoration)
                .color!;
        expect(contrast(word, card), greaterThanOrEqualTo(4.5));
        await gesture.up();
      });

      testWidgets('esm-famil: the stop pill is not a bar, the text is readable', (
        tester,
      ) async {
        await pumpGame(
          tester,
          EsmFamilScreen(
            room: _efRoom(deadline: fixtureNow + 80000),
            controller: GameRig().controller,
          ),
          brightness: brightness,
        );
        expectHugsContent(tester, const Key('ef-submit-p1'));
        // One tick for the field that is filled, none for the empty ones.
        expect(find.byKey(const Key('ef-tick-p1-name')), findsOneWidget);
        expect(find.byKey(const Key('ef-tick-p1-family')), findsNothing);
        final scheme = Theme.of(tester.element(find.byKey(const Key('ef-letter')))).colorScheme;
        final card = cardColor(scheme);
        final letter = tester.widget<Text>(find.byKey(const Key('ef-letter'))).style!.color!;
        expect(contrast(letter, card), greaterThanOrEqualTo(4.5));
        final field = tester.widget<TextField>(find.byKey(const Key('ef-field-p1-name')));
        expect(contrast(field.style!.color!, card), greaterThanOrEqualTo(4.5));
        final hint = tester.widget<TextField>(find.byKey(const Key('ef-field-p1-family')));
        expect(
          contrast(hint.decoration!.hintStyle!.color!, card),
          greaterThanOrEqualTo(4.5),
        );
        expect(find.text('با «ب» بنویسید…'), findsWidgets);
      });
    });
  }

  group('the results', () {
    testWidgets('the podium: winner in the middle with the crown', (tester) async {
      await _pumpEnd(tester, _results());
      await tester.pump(const Duration(milliseconds: 700));
      double x(String k) => tester.getCenter(find.byKey(Key(k))).dx;
      double h(String k) => tester.getSize(find.byKey(Key(k))).height;
      // Right to left: the second place is on the right, the third on the left.
      expect(x('podium-3'), lessThan(x('podium-1')));
      expect(x('podium-1'), lessThan(x('podium-2')));
      expect(h('podium-bar-1'), greaterThan(h('podium-bar-2')));
      expect(h('podium-bar-2'), greaterThan(h('podium-bar-3')));
      expect(find.byKey(const Key('podium-crown')), findsOneWidget);
      expect(
        (tester.getCenter(find.byKey(const Key('podium-crown'))).dx - x('podium-1')).abs(),
        lessThan(2),
      );
      // The crown is above the winner's name.
      expect(
        tester.getBottomLeft(find.byKey(const Key('podium-crown'))).dy,
        lessThan(tester.getTopLeft(find.text('سارا').first).dy),
      );
      // The fourth is a row below.
      expect(find.byKey(const Key('end-score-p4')), findsOneWidget);
      expect(
        tester.getTopLeft(find.byKey(const Key('end-score-p4'))).dy,
        greaterThan(tester.getBottomLeft(find.byKey(const Key('end-podium'))).dy - 1),
      );
    });

    testWidgets('screen readers get a name and a number for every bar', (
      tester,
    ) async {
      final handle = tester.ensureSemantics();
      await _pumpEnd(tester, _results());
      await tester.pump(const Duration(milliseconds: 700));
      expect(find.bySemanticsLabel(RegExp('نفر ۱: سارا، ۱۲ امتیاز')), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp('نفر ۲: مینا، ۹ امتیاز')), findsOneWidget);
      for (final (name, truths, dares) in [
        ('سارا', '۵', '۷'),
        ('مینا', '۶', '۳'),
        ('علی', '۴', '۳'),
        ('رضا', '۱', '۳'),
      ]) {
        expect(
          find.bySemanticsLabel(RegExp('$name: حقیقت گفت: $truths، جرئت انجام داد: $dares')),
          findsOneWidget,
          reason: name,
        );
      }
      handle.dispose();
    });

    testWidgets('the legend names the parts of the stacked bars', (tester) async {
      await _pumpEnd(tester, _results());
      expect(find.byKey(const Key('end-legend')), findsOneWidget);
      expect(
        find.descendant(of: find.byKey(const Key('end-legend')), matching: find.text('حقیقت گفت')),
        findsOneWidget,
      );
      expect(find.byKey(const Key('end-bar-p1')), findsOneWidget);
      expect(find.byKey(const Key('end-bar-p4')), findsOneWidget);
      expect(find.byKey(const Key('award-bravest')), findsOneWidget);
    });

    testWidgets('the charts grow in, and a reduced-motion phone sees the end', (
      tester,
    ) async {
      PodiumBarPainter bar(int i) => tester
          .widget<CustomPaint>(find.byKey(Key('podium-bar-$i')))
          .painter! as PodiumBarPainter;
      StackedBarPainter stacked() => tester
          .widget<CustomPaint>(find.byKey(const Key('end-bar-p1')))
          .painter! as StackedBarPainter;

      await _pumpEnd(tester, _results());
      expect(bar(1).progress, lessThan(0.2));
      expect(stacked().progress, lessThan(0.2));
      await tester.pump(const Duration(milliseconds: 300));
      expect(bar(1).progress, inExclusiveRange(0.2, 1));
      await tester.pump(const Duration(milliseconds: 400));
      expect(bar(1).progress, 1);
      expect(stacked().progress, 1);

      await _pumpEnd(tester, _results(), reduceMotion: true);
      expect(bar(1).progress, 1);
      expect(bar(2).progress, 1);
      expect(stacked().progress, 1);
    });

    testWidgets('share as picture hands the PNG to the share sheet', (tester) async {
      final png = Uint8List.fromList([137, 80, 78, 71, 9, 9]);
      final cards = <Widget>[];
      final images = <({Uint8List png, String text})>[];
      final texts = <String>[];
      await _pumpEnd(
        tester,
        _results(),
        overrides: [
          falCaptureProvider.overrideWithValue((context, card) async {
            cards.add(card);
            return png;
          }),
          shareResultsImageProvider.overrideWithValue((bytes, text) async {
            images.add((png: bytes, text: text));
          }),
          shareTextProvider.overrideWithValue((text) async => texts.add(text)),
        ],
      );
      await tapKey(tester, const Key('end-share'));
      await tester.pump();
      await tester.pump();
      expect(cards.single, isA<ResultsShareCard>());
      expect(images, hasLength(1));
      expect(images.single.png, png);
      expect(images.single.text, contains('سارا'));
      expect(images.single.text, contains('۱۲'));
      expect(texts, isEmpty);
    });

    testWidgets('when the picture fails the text is shared', (tester) async {
      final images = <Uint8List>[];
      final texts = <String>[];
      await _pumpEnd(
        tester,
        _results(),
        overrides: [
          falCaptureProvider.overrideWithValue(
            (context, card) async => throw StateError('no picture'),
          ),
          shareResultsImageProvider.overrideWithValue((bytes, text) async {
            images.add(bytes);
          }),
          shareTextProvider.overrideWithValue((text) async => texts.add(text)),
        ],
      );
      await tapKey(tester, const Key('end-share'));
      await tester.pump();
      await tester.pump();
      expect(images, isEmpty);
      expect(texts, hasLength(1));
      expect(texts.single, contains('مینا'));
    });

    testWidgets('the pills are as wide as their text, in both themes', (
      tester,
    ) async {
      for (final b in Brightness.values) {
        await _pumpEnd(tester, _results(), brightness: b);
        for (final k in ['end-share', 'end-again']) {
          await tester.ensureVisible(find.byKey(Key(k)));
          expectHugsContent(tester, Key(k));
        }
      }
    });

    testWidgets('the real capture turns the card into a PNG', (tester) async {
      await pumpGame(tester, const SizedBox());
      final context = tester.element(find.byType(Scaffold));
      final room = _results();
      final card = ResultsShareCard(
        title: 'نتایج',
        summary: '۴ بازیکن',
        rows: resultRows(room),
        awards: const [(key: 'bravest', text: 'شجاع‌ترین: سارا')],
        footer: 'دونگینو',
      );
      final future = tester.runAsync(() => captureFalCard(context, card));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      final png = await future;
      expect(png, isNotNull);
      expect(png!.sublist(0, 4), [137, 80, 78, 71]);
      expect(png.length, greaterThan(2000));
    });

    testWidgets('the share card lays out at the width of the pipeline', (
      tester,
    ) async {
      final room = _results();
      await pumpGame(
        tester,
        Align(
          alignment: Alignment.topLeft,
          child: OverflowBox(
            alignment: Alignment.topLeft,
            minWidth: FalShareCard.width,
            maxWidth: FalShareCard.width,
            minHeight: 0,
            maxHeight: double.infinity,
            child: ResultsShareCard(
              title: 'نتایج',
              summary: '۴ بازیکن',
              rows: resultRows(room),
              awards: const [(key: 'bravest', text: 'شجاع‌ترین: سارا')],
              footer: 'دونگینو',
            ),
          ),
        ),
      );
      expect(tester.takeException(), isNull);
      expect(
        tester.getSize(find.byType(ResultsShareCard)).width,
        FalShareCard.width,
      );
      expect(find.byKey(const Key('share-title')), findsOneWidget);
    });
  });
}
