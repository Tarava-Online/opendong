import 'dart:io';

import 'package:dongino/features/games/chance_screen.dart';
import 'package:dongino/features/games/truth_dare_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';
import 'games_pump.dart';

const _dare = {'id': 'd1', 'kind': 'dare', 'text': 'یک شعر بخوان'};
const _truth = {'id': 't1', 'kind': 'truth', 'text': 'یک راز بگو'};

Map<String, Object?> _view({
  String phase = 'card',
  Map<String, Object?>? card = _dare,
  Object? hold = _noHold,
}) => {
  'phase': phase,
  'player_id': 'p1',
  'card': card,
  'cards_left': 14,
  'passes_left': 2,
  'vote': {'yes': 0, 'no': 0, 'voters': 2, 'mine': <String, Object?>{}},
  'hold': ?(hold == _absent ? null : hold),
};

const _absent = 'absent';
const _noHold = {'until': null, 'used': false, 'can_hold': true};

Room _room(Map<String, Object?> view, {List<String> mine = const ['p1'], bool host = false}) =>
    parseRoom(
      roomJson(
        game: 'truth_dare',
        mine: mine,
        isHost: host,
        view: view,
        players: [playerJson('p1', name: 'علی'), playerJson('p2', name: 'رضا')],
      ),
    );

Future<GameRig> _pump(WidgetTester tester, Room room) async {
  final rig = GameRig();
  await pumpGame(
    tester,
    TruthDareScreen(room: room, controller: rig.controller),
  );
  return rig;
}

void main() {
  const holdKey = Key('td-hold');

  group('hold time', () {
    testWidgets('the current player sees the pill and the hint on a dare', (
      tester,
    ) async {
      await _pump(tester, _room(_view()));
      expect(find.byKey(holdKey), findsOneWidget);
      expect(find.text('نگه داشتن وقت'), findsOneWidget);
      expect(
        textOf(tester, const Key('td-hold-hint')),
        'یک بار در هر نوبت · بعد از ۵ دقیقه خودش ادامه می‌دهد',
      );
    });

    testWidgets('the host sees it for another player, and sends it', (
      tester,
    ) async {
      final rig = await _pump(tester, _room(_view(), mine: ['p2'], host: true));
      expect(find.byKey(holdKey), findsOneWidget);
      await tapKey(tester, holdKey);
      expect(rig.lastAction.type, 'hold');
      expect(rig.lastAction.playerId, 'p2');
    });

    testWidgets('the current player taps and sends hold', (tester) async {
      final rig = await _pump(tester, _room(_view()));
      await tapKey(tester, holdKey);
      expect(rig.lastAction.type, 'hold');
      expect(rig.lastAction.playerId, 'p1');
      expect(rig.lastAction.data, isEmpty);
    });

    testWidgets('another player has no pill', (tester) async {
      await _pump(tester, _room(_view(), mine: ['p2']));
      expect(find.byKey(holdKey), findsNothing);
    });

    testWidgets('no pill on a truth, when used, or off the card phase', (
      tester,
    ) async {
      await _pump(tester, _room(_view(card: _truth)));
      expect(find.byKey(holdKey), findsNothing);
      await _pump(
        tester,
        _room(_view(hold: {'until': null, 'used': true, 'can_hold': false})),
      );
      expect(find.byKey(holdKey), findsNothing);
      await _pump(tester, _room(_view(phase: 'vote')));
      expect(find.byKey(holdKey), findsNothing);
    });

    testWidgets('a running hold shows the time left and «ادامه»', (
      tester,
    ) async {
      final rig = await _pump(
        tester,
        _room(
          _view(
            hold: {'until': fixtureNow + 240000, 'used': true, 'can_hold': false},
          ),
        ),
      );
      expect(find.byKey(holdKey), findsNothing);
      expect(find.text('وقت نگه داشته شد'), findsOneWidget);
      expect(textOf(tester, const Key('td-held-left')), '۴:۰۰');
      await tapKey(tester, const Key('td-resume'));
      expect(rig.lastAction.type, 'resume');
      expect(rig.lastAction.playerId, 'p1');
    });

    testWidgets('a running hold is not resumed by another player', (
      tester,
    ) async {
      await _pump(
        tester,
        _room(
          _view(hold: {'until': fixtureNow + 240000, 'used': true, 'can_hold': false}),
          mine: ['p2'],
        ),
      );
      expect(find.byKey(const Key('td-resume')), findsNothing);
    });

    testWidgets('a view without a hold key still works', (tester) async {
      await _pump(tester, _room(_view(hold: _absent)));
      expect(find.byKey(const Key('td-card')), findsOneWidget);
      expect(find.byKey(holdKey), findsNothing);
      expect(find.byKey(const Key('td-done')), findsOneWidget);
    });

    test('the hold is parsed null-safely', () {
      final v = TruthDareView.fromJson({
        'phase': 'card',
        'card': null,
        'vote': <String, Object?>{},
      });
      expect(v.hold.canHold, isFalse);
      expect(v.hold.until, isNull);
      final w = TruthDareView.fromJson({
        'phase': 'card',
        'vote': <String, Object?>{},
        'hold': {'until': 5, 'used': true, 'can_hold': false},
      });
      expect(w.hold.until, 5);
      expect(w.hold.used, isTrue);
      expect(w.hold.runningAt(4), isTrue);
      expect(w.hold.runningAt(5), isFalse);
    });

    testWidgets('hold_used shows its own message', (tester) async {
      final rig = await _pump(tester, _room(_view()));
      rig.repo.failures.add(const GamesException(GamesErrors.holdUsed));
      await tapKey(tester, holdKey);
      await settleRequests(tester);
      expect(find.text('وقت این نوبت یک بار نگه داشته شده است'), findsOneWidget);
    });

    testWidgets('the bottom row keeps done, pass and the host skip', (
      tester,
    ) async {
      await _pump(tester, _room(_view(), host: true));
      for (final k in ['td-done', 'td-pass', 'td-next']) {
        expect(find.byKey(Key(k)), findsOneWidget, reason: k);
      }
    });
  });

  group('qahvechi (the dice mode)', () {
    testWidgets('the title reads «قهوه‌چی»', (tester) async {
      final room = parseRoom(
        roomJson(
          game: 'chance',
          view: {
            'phase': 'shown',
            'mode': 'dice',
            'face': 4,
            'sips': 4,
            'picked_id': 'p1',
            'next_id': 'p1',
            'weights': <Object?>[],
            'ratings': {'yes': 0, 'no': 0, 'mine': <String, Object?>{}},
            'history': <Object?>[],
          },
          players: [playerJson('p1', name: 'علی')],
        ),
      );
      final rig = GameRig();
      await pumpGame(
        tester,
        ChanceScreen(room: room, controller: rig.controller),
      );
      await tester.pump(const Duration(seconds: 2));
      expect(find.text('قهوه‌چی'), findsOneWidget);
      expect(find.byKey(const Key('ch-table')), findsOneWidget);
      expect(find.byKey(const Key('ch-next')), findsOneWidget);
    });

    test('the mode ids stay: dice is «قهوه‌چی», qahvechi is «مهمان‌دار»', () {
      expect(ChanceView.dice, 'dice');
      expect(ChanceView.qahvechi, 'qahvechi');
    });

    testWidgets('the dice tile asset loads', (tester) async {
      final data = await rootBundle.load('assets/games/tiles/dice.webp');
      expect(data.lengthInBytes, greaterThan(1000));
    });
  });

  test('no emerald, mint or orange in lib/features/games', () {
    final bad = RegExp(
      r'GameColors\.(emerald|mint|orange)|Colors\.(green|orange)',
    );
    for (final f in Directory('lib/features/games').listSync()) {
      if (f is! File || !f.path.endsWith('.dart')) continue;
      expect(bad.hasMatch(f.readAsStringSync()), isFalse, reason: f.path);
    }
    final style = File('lib/features/games/game_style.dart').readAsStringSync();
    expect(style.contains('emerald'), isFalse);
    expect(style.contains('mint'), isFalse);
    expect(style.contains('orange'), isFalse);
  });

  test('the truth-or-dare screen takes its colours from the palette', () {
    final source = File(
      'lib/features/games/truth_dare_screen.dart',
    ).readAsStringSync();
    expect(source.contains('GamePalette'), isTrue);
    expect(source.contains('GameColors'), isFalse);
  });

  testWidgets('the pass pill says free at a level where a skip is free', (
    tester,
  ) async {
    await _pump(tester, _room({..._view(), 'free_skip': true, 'passes_left': 0}));
    expect(find.text('رد کردن (رایگان)'), findsOneWidget);
    expect(find.text('رد کردن (−۱)'), findsNothing);
    await _pump(tester, _room({..._view(), 'passes_left': 0}));
    expect(find.text('رد کردن (−۱)'), findsOneWidget);
  });
}
