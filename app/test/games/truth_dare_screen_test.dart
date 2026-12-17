import 'package:dongino/features/games/truth_dare_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';
import 'games_pump.dart';

Map<String, Object?> _view(
  String phase, {
  String player = 'p1',
  Map<String, Object?>? card,
  int passes = 2,
  Map<String, Object?>? vote,
}) => {
  'phase': phase,
  'player_id': player,
  'card': card,
  'cards_left': 14,
  'passes_left': passes,
  'vote': vote ?? {'yes': 0, 'no': 0, 'voters': 2, 'mine': <String, Object?>{}},
};

const _card = {'id': 'c1', 'kind': 'truth', 'text': 'بزرگ‌ترین ترست چیست؟'};

Room _room(
  Map<String, Object?> view, {
  List<String> mine = const ['p1'],
  bool host = false,
}) => parseRoom(
  roomJson(
    game: 'truth_dare',
    mine: mine,
    isHost: host,
    view: view,
    players: [
      playerJson('p1', name: 'علی'),
      playerJson('p2', name: 'رضا'),
      playerJson('p3', name: 'نیکا', dependent: true, band: 'child'),
    ],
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
  testWidgets('card: the name of the other player is put in', (tester) async {
    const card = {'id': 'c2', 'kind': 'truth', 'text': 'به {b} چه گفتی؟'};
    await _pump(
      tester,
      _room(_view('card', card: {...card, 'other_id': 'p2'})),
    );
    expect(textOf(tester, const Key('td-card')), 'به رضا چه گفتی؟');
    // Somebody who is gone from the group has no name any more.
    await _pump(
      tester,
      _room(_view('card', card: {...card, 'other_id': 'gone'})),
    );
    expect(textOf(tester, const Key('td-card')), 'به یکی از جمع چه گفتی؟');
  });

  testWidgets('choose: the current player picks truth or dare', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_view('choose')));
    expect(textOf(tester, const Key('header-turn')), contains('علی'));
    await tapKey(tester, const Key('td-truth'));
    expect(rig.lastAction.type, 'choose');
    expect(rig.lastAction.data, {'kind': 'truth'});
    expect(rig.lastAction.playerId, 'p1');
    await tapKey(tester, const Key('td-dare'));
    expect(rig.lastAction.data, {'kind': 'dare'});
  });

  testWidgets('choose: the others see who is choosing', (tester) async {
    await _pump(tester, _room(_view('choose'), mine: ['p2']));
    expect(find.byKey(const Key('td-truth')), findsNothing);
    expect(find.textContaining('علی'), findsWidgets);
    expect(find.byKey(const Key('games-waiting')), findsOneWidget);
  });

  testWidgets('choose: a guardian picks for the child', (tester) async {
    final rig = await _pump(
      tester,
      _room(_view('choose', player: 'p3'), mine: ['p1', 'p3']),
    );
    await tapKey(tester, const Key('td-truth'));
    expect(rig.lastAction.playerId, 'p3');
  });

  testWidgets('card: done and pass for the current player', (tester) async {
    final rig = await _pump(tester, _room(_view('card', card: _card)));
    expect(textOf(tester, const Key('td-card')), 'بزرگ‌ترین ترست چیست؟');
    // The passes left are in the header: «رد: ۲ از ۲ مانده».
    expect(
      find.descendant(
        of: find.byKey(const Key('header-passes')),
        matching: find.text('رد: ۲ از ۲ مانده'),
      ),
      findsOneWidget,
    );
    await tapKey(tester, const Key('td-pass'));
    expect(rig.lastAction.type, 'pass');
    await tapKey(tester, const Key('td-done'));
    expect(rig.lastAction.type, 'done');
  });

  testWidgets('card: without passes the button says it costs a point', (
    tester,
  ) async {
    await _pump(tester, _room(_view('card', card: _card, passes: 0)));
    expect(find.textContaining('یک امتیاز'), findsOneWidget);
  });

  testWidgets('card: the others see the card but have no buttons', (
    tester,
  ) async {
    await _pump(tester, _room(_view('card', card: _card), mine: ['p2']));
    expect(find.byKey(const Key('td-card')), findsOneWidget);
    expect(find.byKey(const Key('td-done')), findsNothing);
    expect(find.byKey(const Key('td-pass')), findsNothing);
  });

  testWidgets('vote: others vote, the current player does not', (tester) async {
    final rig = await _pump(
      tester,
      _room(_view('vote', card: _card), mine: ['p2']),
    );
    await tapKey(tester, const Key('vote-yes'));
    expect(rig.lastAction.type, 'vote');
    expect(rig.lastAction.playerId, 'p2');
    expect(rig.lastAction.data, {'agree': true});
    await _pump(tester, _room(_view('vote', card: _card)));
    expect(find.byKey(const Key('vote-yes')), findsNothing);
  });

  testWidgets('vote: two players on one phone vote one after the other', (
    tester,
  ) async {
    Room room(Map<String, bool> cast) => _room(
      _view(
        'vote',
        card: _card,
        vote: {'yes': cast.length, 'no': 0, 'voters': 2, 'mine': cast},
      ),
      mine: ['p2', 'p3'],
    );
    var rig = await _pump(tester, room({}));
    expect(textOf(tester, const Key('vote-player')), 'رضا');
    await tapKey(tester, const Key('vote-yes'));
    expect(rig.lastAction.playerId, 'p2');
    rig = await _pump(tester, room({'p2': true}));
    expect(textOf(tester, const Key('vote-player')), 'نیکا');
    await tapKey(tester, const Key('vote-yes'));
    expect(rig.lastAction.playerId, 'p3');
    await _pump(tester, room({'p2': true, 'p3': true}));
    expect(find.byKey(const Key('vote-done')), findsOneWidget);
  });

  testWidgets('the host can skip a player who is gone', (tester) async {
    final rig = await _pump(
      tester,
      _room(_view('card', card: _card), mine: ['p2'], host: true),
    );
    await tapKey(tester, const Key('td-next'));
    expect(rig.lastAction.type, 'next');
    expect(rig.lastAction.playerId, 'p2');
    await _pump(tester, _room(_view('card', card: _card), mine: ['p2']));
    expect(find.byKey(const Key('td-next')), findsNothing);
  });

  testWidgets('an unknown phase is a plain waiting state', (tester) async {
    await _pump(tester, _room(_view('sleeping')));
    expect(find.byKey(const Key('games-waiting')), findsOneWidget);
  });

  testWidgets('dark theme at scale 1.3 does not overflow', (tester) async {
    final rig = GameRig();
    await pumpGame(
      tester,
      TruthDareScreen(
        room: _room(_view('card', card: _card), host: true),
        controller: rig.controller,
      ),
      brightness: Brightness.dark,
    );
    expect(tester.takeException(), isNull);
  });
}
