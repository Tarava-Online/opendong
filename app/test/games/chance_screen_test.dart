import 'package:dongino/features/games/chance_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';
import 'games_pump.dart';

Map<String, Object?> _view(
  String phase, {
  String mode = 'chore',
  Map<String, Object?>? card,
  String? picked,
  int? face,
  List<int>? faceWeights,
  String? next,
  int? sips,
  Map<String, Object?>? ratings,
  List<Map<String, Object?>> history = const [],
}) => {
  'phase': phase,
  'mode': mode,
  'card': card,
  'weights': [
    {'player_id': 'p1', 'weight': 100},
    {'player_id': 'p2', 'weight': 140},
    {'player_id': 'p3', 'weight': 60},
  ],
  'picked_id': picked,
  'face': face,
  'face_weights': faceWeights,
  'next_id': next,
  'sips': sips,
  'ratings': ratings ?? {'yes': 0, 'no': 0, 'mine': <String, Object?>{}},
  'history': history,
};

Room _room(
  Map<String, Object?> view, {
  List<String> mine = const ['p1'],
  bool host = true,
  bool driver = false,
}) =>
    parseRoom(
      roomJson(
        game: 'chance',
        isHost: host,
        mine: mine,
        view: view,
        players: [
          playerJson('p1', name: 'علی'),
          playerJson('p2', name: 'رضا', driver: driver),
          playerJson('p3', name: 'نیکا', dependent: true, band: 'child'),
        ],
      ),
    );

Future<GameRig> _pump(
  WidgetTester tester,
  Room room, {
  Brightness brightness = Brightness.light,
}) async {
  final rig = GameRig();
  await pumpGame(
    tester,
    ChanceScreen(room: room, controller: rig.controller),
    brightness: brightness,
  );
  return rig;
}

void main() {
  testWidgets('ready: the weights are always visible and an adult rolls', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_view('ready')));
    expect(find.byKey(const Key('ch-weights')), findsOneWidget);
    for (final id in ['p1', 'p2', 'p3']) {
      expect(find.byKey(Key('weight-$id')), findsOneWidget);
    }
    // 100 + 140 + 60 = 300: 33 %, 47 %, 20 %.
    expect(find.text('۴۷٪'), findsOneWidget);
    await tapKey(tester, const Key('ch-roll'));
    expect(rig.lastAction.type, 'roll');
    expect(rig.lastAction.playerId, 'p1');
  });

  testWidgets('ready: a phone with only a child cannot roll', (tester) async {
    await _pump(tester, _room(_view('ready'), mine: ['p3']));
    expect(find.byKey(const Key('ch-roll')), findsNothing);
    expect(find.byKey(const Key('ch-weights')), findsOneWidget);
  });

  testWidgets('ready: dice show the chance of each face', (tester) async {
    // Not the weights of the contract: they must come from the view.
    await _pump(
      tester,
      _room(
        _view('ready', mode: 'dice', faceWeights: [40, 25, 15, 10, 6, 4]),
      ),
    );
    final odds = textOf(tester, const Key('ch-dice-odds'));
    expect(odds, contains('۱=۴۰٪'));
    expect(odds, contains('۶=۴٪'));
  });

  testWidgets('ready: the chances name the player whose dice come next', (
    tester,
  ) async {
    await _pump(
      tester,
      _room(
        _view(
          'ready',
          mode: 'dice',
          next: 'p2',
          faceWeights: [28, 23, 17, 10, 38, 9],
        ),
      ),
    );
    final odds = textOf(tester, const Key('ch-dice-odds'));
    expect(odds, contains('رضا'));
    expect(odds, contains('۵=۳۰٪'));
  });

  testWidgets('the sips of a driver are juice or soda', (tester) async {
    await _pump(
      tester,
      _room(
        _view('shown', mode: 'dice', picked: 'p2', face: 2, sips: 2),
        driver: true,
      ),
    );
    expect(textOf(tester, const Key('ch-sips')), contains('نوشابه'));
  });

  testWidgets('ready: no chances of the faces without face_weights', (
    tester,
  ) async {
    await _pump(tester, _room(_view('ready', mode: 'dice')));
    expect(find.byKey(const Key('ch-dice-odds')), findsNothing);
  });

  testWidgets('the roll runs through the list, then shows the server pick', (
    tester,
  ) async {
    final rig = GameRig();
    Future<void> show(Room room) => pumpGame(
      tester,
      ChanceScreen(room: room, controller: rig.controller),
    );
    await show(_room(_view('ready', mode: 'wheel')));
    expect(find.byKey(const Key('ch-spin')), findsNothing);

    await show(_room(_view('shown', mode: 'wheel', picked: 'p2')));
    await tester.pump(const Duration(milliseconds: 200));
    // Still rolling: no result yet.
    expect(find.byKey(const Key('ch-spin')), findsOneWidget);
    expect(find.byKey(const Key('ch-result')), findsNothing);

    await tester.pump(const Duration(seconds: 2));
    expect(find.byKey(const Key('ch-spin')), findsNothing);
    // The result is the one of the server.
    expect(textOf(tester, const Key('ch-result')), contains('رضا'));
  });

  testWidgets('joining while a result is shown skips the animation', (
    tester,
  ) async {
    await _pump(tester, _room(_view('shown', mode: 'wheel', picked: 'p3')));
    expect(find.byKey(const Key('ch-spin')), findsNothing);
    expect(textOf(tester, const Key('ch-result')), contains('نیکا'));
  });

  testWidgets('shown chore: the card, next, and swap for the picked player', (
    tester,
  ) async {
    final room = _room(
      _view(
        'shown',
        card: {'id': 'k1', 'text': 'ظرف‌ها را بشور'},
        picked: 'p1',
      ),
    );
    final rig = await _pump(tester, room);
    await tester.pump(const Duration(seconds: 2));
    expect(textOf(tester, const Key('ch-card')), 'ظرف‌ها را بشور');
    await tapKey(tester, const Key('ch-swap'));
    expect(rig.lastAction.type, 'swap');
    expect(rig.lastAction.playerId, 'p1');
    await tapKey(tester, const Key('ch-next'));
    expect(rig.lastAction.type, 'next');
  });

  testWidgets('shown chore: another phone has no swap', (tester) async {
    await _pump(
      tester,
      _room(
        _view('shown', card: {'id': 'k1', 'text': 'x'}, picked: 'p2'),
        mine: ['p1'],
      ),
    );
    await tester.pump(const Duration(seconds: 2));
    expect(find.byKey(const Key('ch-swap')), findsNothing);
    expect(find.byKey(const Key('ch-next')), findsOneWidget);
  });

  testWidgets('shown dice: the face and the sips of the server', (
    tester,
  ) async {
    await _pump(
      tester,
      _room(_view('shown', mode: 'dice', picked: 'p2', face: 3, sips: 3)),
    );
    await tester.pump(const Duration(seconds: 2));
    expect(textOf(tester, const Key('ch-result')), '۳ آمد: رضا');
    expect(textOf(tester, const Key('ch-sips')), '۳ جرعه');
    expect(find.byKey(const Key('ch-young-note')), findsNothing);
  });

  testWidgets('shown dice: a child gets sips of juice or soda', (
    tester,
  ) async {
    await _pump(
      tester,
      _room(_view('shown', mode: 'dice', picked: 'p3', face: 2, sips: 2)),
    );
    await tester.pump(const Duration(seconds: 2));
    expect(
      textOf(tester, const Key('ch-sips')),
      '۲ جرعه آب‌میوه یا نوشابه',
    );
  });

  testWidgets('shown dice: faces 5 and 6 have their own texts', (
    tester,
  ) async {
    await _pump(
      tester,
      _room(_view('shown', mode: 'dice', picked: 'p2', face: 5)),
    );
    await tester.pump(const Duration(seconds: 2));
    expect(textOf(tester, const Key('ch-sips')), contains('انتخاب'));
    expect(find.byKey(const Key('ch-young-note')), findsOneWidget);
    await _pump(
      tester,
      _room(_view('shown', mode: 'dice', picked: 'p2', face: 6)),
    );
    await tester.pump(const Duration(seconds: 2));
    expect(textOf(tester, const Key('ch-sips')), contains('همه'));
    expect(find.byKey(const Key('ch-young-note')), findsOneWidget);
  });

  testWidgets('shown qahvechi: the others rate, the picked one does not', (
    tester,
  ) async {
    final rig = await _pump(
      tester,
      _room(_view('shown', mode: 'qahvechi', picked: 'p2'), mine: ['p1']),
    );
    await tester.pump(const Duration(seconds: 2));
    await tapKey(tester, const Key('ch-rate-yes'));
    expect(rig.lastAction.type, 'rate');
    expect(rig.lastAction.data, {'agree': true});
    await tapKey(tester, const Key('ch-rate-no'));
    expect(rig.lastAction.data, {'agree': false});

    await _pump(
      tester,
      _room(_view('shown', mode: 'qahvechi', picked: 'p2'), mine: ['p2']),
    );
    await tester.pump(const Duration(seconds: 2));
    expect(find.byKey(const Key('ch-rate-yes')), findsNothing);
  });

  testWidgets('shown qahvechi: a rating that is cast is shown as done', (
    tester,
  ) async {
    await _pump(
      tester,
      _room(
        _view(
          'shown',
          mode: 'qahvechi',
          picked: 'p2',
          ratings: {
            'yes': 1,
            'no': 0,
            'mine': {'p1': true},
          },
        ),
      ),
    );
    await tester.pump(const Duration(seconds: 2));
    expect(find.byKey(const Key('ch-rate-yes')), findsNothing);
    expect(find.byKey(const Key('ch-rated')), findsOneWidget);
  });

  testWidgets('shown qahvechi: two players on one phone rate in turn', (
    tester,
  ) async {
    Future<GameRig> show(Map<String, bool> cast) => _pump(
      tester,
      _room(
        _view(
          'shown',
          mode: 'qahvechi',
          picked: 'p2',
          ratings: {'yes': cast.length, 'no': 0, 'mine': cast},
        ),
        mine: ['p1', 'p2', 'p3'],
      ),
    );
    var rig = await show({});
    expect(textOf(tester, const Key('vote-player')), 'علی');
    await tapKey(tester, const Key('ch-rate-yes'));
    expect(rig.lastAction.playerId, 'p1');
    rig = await show({'p1': true});
    expect(textOf(tester, const Key('vote-player')), 'نیکا');
    await tapKey(tester, const Key('ch-rate-yes'));
    expect(rig.lastAction.playerId, 'p3');
    await show({'p1': true, 'p3': true});
    expect(find.byKey(const Key('ch-rated')), findsOneWidget);
  });

  testWidgets('a phone that is not the host has next but no finish', (
    tester,
  ) async {
    await _pump(tester, _room(_view('shown', picked: 'p2'), host: false));
    expect(find.byKey(const Key('ch-next')), findsOneWidget);
    expect(find.byKey(const Key('ch-finish')), findsNothing);
  });

  testWidgets('the host can end the game after a confirmation', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_view('ready')));
    await tester.ensureVisible(find.byKey(const Key('ch-finish')));
    await tester.tap(find.byKey(const Key('ch-finish')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // The dialog's confirm button has the same label.
    await tester.tap(find.widgetWithText(FilledButton, 'پایان بازی'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(rig.lastAction.type, 'finish');
  });

  testWidgets('the last results are listed', (tester) async {
    await _pump(
      tester,
      _room(
        _view(
          'ready',
          mode: 'dice',
          history: [
            {'player_id': 'p2', 'face': 4},
            {'player_id': 'p1', 'text': 'جارو'},
          ],
        ),
      ),
    );
    expect(find.byKey(const Key('ch-history')), findsOneWidget);
    expect(find.textContaining('جارو'), findsOneWidget);
  });

  testWidgets('an unknown phase is a plain waiting state', (tester) async {
    await _pump(tester, _room(_view('spinning')));
    expect(find.byKey(const Key('games-waiting')), findsOneWidget);
    expect(find.byKey(const Key('ch-weights')), findsOneWidget);
  });

  testWidgets('dark theme at scale 1.3 does not overflow', (tester) async {
    await _pump(
      tester,
      _room(
        _view('ready', mode: 'dice', faceWeights: [34, 27, 19, 12, 5, 3]),
      ),
      brightness: Brightness.dark,
    );
    await _pump(
      tester,
      _room(
        _view('shown', mode: 'dice', picked: 'p2', face: 2, sips: 2),
      ),
      brightness: Brightness.dark,
    );
    await tester.pump(const Duration(seconds: 2));
    expect(tester.takeException(), isNull);
  });
}
