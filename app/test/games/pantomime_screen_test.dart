import 'package:dongino/features/games/pantomime_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';
import 'games_pump.dart';

const _secret = 'شتر‌مرغ';

Map<String, Object?> _view(
  String phase, {
  int team = 0,
  String actor = 'p1',
  bool withSecret = false,
  List<int> scores = const [1, 2],
  String? word,
  bool objection = false,
  Map<String, Object?>? vote,
  Map<String, Object?>? last,
  List<Object?>? choices,
  String? category,
  int? points,
}) => {
  'choices': choices,
  'category': category,
  'points': points,
  'phase': phase,
  'round': 1,
  'rounds': 2,
  'team': team,
  'actor_id': actor,
  'secret': withSecret
      ? {'player_id': actor, 'text': _secret, 'category': 'animal'}
      : null,
  'team_scores': scores,
  'words_done': 0,
  'word': word,
  'objection': objection ? {'team': 1} : null,
  'objections_left': [1, 1],
  'vote': vote ?? {'yes': 0, 'no': 0, 'voters': 3, 'mine': <String, Object?>{}},
  'last': last,
};

/// Ali (p1) and Sara (p3) are team 0, Reza (p2) and Nika (p4) team 1.
Room _room(
  Map<String, Object?> view, {
  List<String> mine = const ['p1'],
  int? deadline,
  bool host = false,
}) => parseRoom(
  roomJson(
    game: 'pantomime',
    mine: mine,
    isHost: host,
    deadline: deadline,
    view: view,
    players: [
      playerJson('p1', name: 'علی', team: 0),
      playerJson('p2', name: 'رضا', team: 1),
      playerJson('p3', name: 'سارا', team: 0),
      playerJson('p4', name: 'نیکا', team: 1, dependent: true, band: 'child'),
    ],
  ),
);

Future<GameRig> _pump(
  WidgetTester tester,
  Room room, {
  double scale = 1.3,
  Brightness brightness = Brightness.light,
}) async {
  final rig = GameRig();
  await pumpGame(
    tester,
    PantomimeScreen(room: room, controller: rig.controller),
    scale: scale,
    brightness: brightness,
  );
  return rig;
}

void main() {
  testWidgets('ready: the phone of the actor names the actor and begins', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_view('ready')));
    expect(textOf(tester, const Key('pt-ready-text')), contains('علی'));
    expect(find.byKey(const Key('secret-card')), findsNothing);
    await tapKey(tester, const Key('pt-begin'));
    expect(rig.lastAction.type, 'begin');
    expect(rig.lastAction.playerId, 'p1');
  });

  const choices = [
    {
      'category': 'حیوان',
      'levels': ['easy', 'medium', 'hard'],
    },
    {
      'category': 'فیلم و سریال',
      'levels': ['medium', 'nope'],
    },
  ];

  testWidgets('ready: the actor picks a category, then a level', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_view('ready', choices: choices)));
    expect(find.byKey(const Key('pt-begin')), findsNothing);
    await tapKey(tester, const Key('pt-category-1'));
    // Only the levels that are left, and no level this build does not know.
    expect(find.byKey(const Key('pt-level-medium')), findsOneWidget);
    expect(find.byKey(const Key('pt-level-easy')), findsNothing);
    await tapKey(tester, const Key('pt-other-category'));
    await tapKey(tester, const Key('pt-category-0'));
    expect(textOf(tester, const Key('pt-picked')), contains('حیوان'));
    expect(find.textContaining('۳۰'), findsOneWidget);
    await tapKey(tester, const Key('pt-level-hard'));
    expect(rig.lastAction.type, 'begin');
    expect(rig.lastAction.data, {'category': 'حیوان', 'level': 'hard'});
  });

  testWidgets('ready: a random word', (tester) async {
    final rig = await _pump(tester, _room(_view('ready', choices: choices)));
    await tapKey(tester, const Key('pt-random'));
    expect(rig.lastAction.type, 'begin');
    expect(rig.lastAction.data, isEmpty);
  });

  testWidgets('acting: everybody sees the category and the points', (
    tester,
  ) async {
    await _pump(
      tester,
      _room(
        _view('acting', category: 'حیوان', points: 30),
        mine: ['p3'],
      ),
    );
    expect(textOf(tester, const Key('pt-category')), 'حیوان');
    expect(textOf(tester, const Key('pt-worth')), 'سخت · ۳۰ امتیاز');
  });

  testWidgets('ready: another phone only waits', (tester) async {
    await _pump(tester, _room(_view('ready'), mine: ['p2']));
    expect(textOf(tester, const Key('pt-ready-text')), contains('علی'));
    expect(find.byKey(const Key('pt-begin')), findsNothing);
  });

  testWidgets('a child can be the actor: the guardian phone hands it over', (
    tester,
  ) async {
    final rig = await _pump(
      tester,
      _room(_view('ready', team: 1, actor: 'p4'), mine: ['p2', 'p4']),
    );
    expect(textOf(tester, const Key('pt-ready-text')), contains('نیکا'));
    await tapKey(tester, const Key('pt-begin'));
    expect(rig.lastAction.playerId, 'p4');
  });

  testWidgets('acting: the secret is not in the tree until it is held', (
    tester,
  ) async {
    final rig = await _pump(
      tester,
      _room(
        _view('acting', withSecret: true),
        deadline: fixtureNow + 60000,
      ),
    );
    expect(find.text(_secret), findsNothing);
    expect(find.byKey(const Key('secret-text')), findsNothing);
    expect(find.textContaining('شتر'), findsNothing);
    expect(find.byKey(const Key('secret-hint')), findsOneWidget);
    expect(find.text('۱:۰۰'), findsOneWidget);

    final gesture = await tester.startGesture(
      tester.getCenter(find.byKey(const Key('secret-card'))),
    );
    await tester.pump();
    expect(find.text(_secret), findsOneWidget);

    await gesture.up();
    await tester.pump();
    expect(find.text(_secret), findsNothing);
    expect(find.byKey(const Key('secret-hint')), findsOneWidget);

    await tapKey(tester, const Key('pt-skip'));
    expect(rig.lastAction.type, 'skip');
    expect(rig.lastAction.playerId, 'p1');
  });

  testWidgets('acting: a cancelled hold hides the secret again', (
    tester,
  ) async {
    await _pump(tester, _room(_view('acting', withSecret: true)));
    final gesture = await tester.startGesture(
      tester.getCenter(find.byKey(const Key('secret-card'))),
    );
    await tester.pump();
    expect(find.text(_secret), findsOneWidget);
    await gesture.cancel();
    await tester.pump();
    expect(find.text(_secret), findsNothing);
  });

  testWidgets('acting: a judge of the other team sees no secret, only buttons', (
    tester,
  ) async {
    final rig = await _pump(
      tester,
      _room(_view('acting'), mine: ['p2'], deadline: fixtureNow + 30000),
    );
    expect(find.byKey(const Key('secret-card')), findsNothing);
    expect(find.byKey(const Key('pt-skip')), findsNothing);
    await tapKey(tester, const Key('pt-correct'));
    expect(rig.lastAction.type, 'correct');
    expect(rig.lastAction.playerId, 'p2');
    await tapKey(tester, const Key('pt-foul'));
    expect(rig.lastAction.type, 'foul');
  });

  testWidgets('acting: one phone with both teams has the word and the judge', (
    tester,
  ) async {
    final rig = await _pump(
      tester,
      _room(
        _view('acting', withSecret: true),
        mine: ['p1', 'p2', 'p3', 'p4'],
        deadline: fixtureNow + 30000,
      ),
    );
    expect(find.byKey(const Key('pt-skip')), findsOneWidget);
    expect(find.byKey(const Key('pt-guess')), findsNothing);
    await tapKey(tester, const Key('pt-correct'));
    expect(rig.lastAction.type, 'correct');
    expect(rig.lastAction.playerId, 'p2');
  });

  testWidgets('acting: a team mate only guesses', (tester) async {
    await _pump(tester, _room(_view('acting'), mine: ['p3']));
    expect(find.byKey(const Key('pt-guess')), findsOneWidget);
    expect(find.byKey(const Key('pt-correct')), findsNothing);
    expect(find.byKey(const Key('secret-card')), findsNothing);
  });

  testWidgets('result: the team that lost the point may object', (
    tester,
  ) async {
    final last = {
      'team': 0,
      'actor_id': 'p1',
      'word': 'میز',
      'outcome': 'correct',
    };
    // Team 0 got the point, so team 1 (Reza) may object.
    final rig = await _pump(
      tester,
      _room(
        _view('result', last: last, word: 'میز'),
        mine: ['p2'],
        deadline: fixtureNow + 10000,
      ),
    );
    expect(find.byKey(const Key('pt-outcome')), findsOneWidget);
    expect(textOf(tester, const Key('pt-word')), contains('میز'));
    await tapKey(tester, const Key('pt-object'));
    expect(rig.lastAction.type, 'object');
    expect(rig.lastAction.playerId, 'p2');
  });

  testWidgets('result: the team with the point cannot object', (tester) async {
    final last = {
      'team': 0,
      'actor_id': 'p1',
      'word': 'میز',
      'outcome': 'correct',
    };
    await _pump(
      tester,
      _room(_view('result', last: last), mine: ['p1', 'p3']),
    );
    expect(find.byKey(const Key('pt-object')), findsNothing);
  });

  testWidgets('result: after a foul the acting team may object', (
    tester,
  ) async {
    final last = {
      'team': 0,
      'actor_id': 'p1',
      'word': 'میز',
      'outcome': 'foul',
    };
    await _pump(tester, _room(_view('result', last: last), mine: ['p3']));
    expect(find.byKey(const Key('pt-object')), findsOneWidget);
    await _pump(tester, _room(_view('result', last: last), mine: ['p2']));
    expect(find.byKey(const Key('pt-object')), findsNothing);
  });

  testWidgets('result: no objection after a timeout or when one is open', (
    tester,
  ) async {
    final timeout = {
      'team': 0,
      'actor_id': 'p1',
      'word': 'میز',
      'outcome': 'timeout',
    };
    await _pump(tester, _room(_view('result', last: timeout), mine: ['p3']));
    expect(find.byKey(const Key('pt-object')), findsNothing);
    final correct = {...timeout, 'outcome': 'correct'};
    await _pump(
      tester,
      _room(_view('result', last: correct, objection: true), mine: ['p2']),
    );
    expect(find.byKey(const Key('pt-object')), findsNothing);
    expect(find.byKey(const Key('pt-objection-open')), findsOneWidget);
  });

  testWidgets('vote: everyone but the actor votes', (tester) async {
    final last = {
      'team': 0,
      'actor_id': 'p1',
      'word': 'میز',
      'outcome': 'correct',
    };
    final rig = await _pump(
      tester,
      _room(
        _view('vote', last: last),
        mine: ['p3'],
        deadline: fixtureNow + 15000,
      ),
    );
    await tapKey(tester, const Key('vote-yes'));
    expect(rig.lastAction.type, 'vote');
    expect(rig.lastAction.playerId, 'p3');
    expect(rig.lastAction.data, {'agree': true});
    await tapKey(tester, const Key('vote-no'));
    expect(rig.lastAction.data, {'agree': false});
  });

  testWidgets('vote: the actor has no buttons; a cast vote is shown', (
    tester,
  ) async {
    final last = {'team': 0, 'actor_id': 'p1', 'outcome': 'foul'};
    await _pump(tester, _room(_view('vote', last: last), mine: ['p1']));
    expect(find.byKey(const Key('vote-yes')), findsNothing);
    await _pump(
      tester,
      _room(
        _view(
          'vote',
          last: last,
          vote: {
            'yes': 1,
            'no': 0,
            'voters': 3,
            'mine': {'p2': true},
          },
        ),
        mine: ['p2'],
      ),
    );
    expect(find.byKey(const Key('vote-yes')), findsNothing);
    expect(find.byKey(const Key('vote-done')), findsOneWidget);
  });

  testWidgets('vote: two players on one phone vote one after the other', (
    tester,
  ) async {
    final last = {'team': 0, 'actor_id': 'p1', 'outcome': 'foul'};
    Future<GameRig> show(Map<String, bool> cast) => _pump(
      tester,
      _room(
        _view(
          'vote',
          last: last,
          vote: {'yes': cast.length, 'no': 0, 'voters': 3, 'mine': cast},
        ),
        // The actor is on this phone too and is skipped.
        mine: ['p1', 'p2', 'p4'],
      ),
    );

    var rig = await show({});
    expect(textOf(tester, const Key('vote-player')), 'رضا');
    expect(find.byKey(const Key('vote-done')), findsNothing);
    await tapKey(tester, const Key('vote-yes'));
    expect(rig.lastAction.playerId, 'p2');

    rig = await show({'p2': true});
    expect(textOf(tester, const Key('vote-player')), 'نیکا');
    expect(find.byKey(const Key('vote-done')), findsNothing);
    await tapKey(tester, const Key('vote-no'));
    expect(rig.lastAction.playerId, 'p4');
    expect(rig.lastAction.data, {'agree': false});

    await show({'p2': true, 'p4': false});
    expect(find.byKey(const Key('vote-yes')), findsNothing);
    expect(find.byKey(const Key('vote-player')), findsNothing);
    expect(find.byKey(const Key('vote-done')), findsOneWidget);
  });

  testWidgets('the scores of both teams are shown', (tester) async {
    await _pump(tester, _room(_view('ready', scores: const [3, 5])));
    expect(find.byKey(const Key('team-score-0')), findsOneWidget);
    expect(find.descendant(
      of: find.byKey(const Key('team-score-1')),
      matching: find.text('۵'),
    ), findsOneWidget);
  });

  testWidgets('an unknown phase is a plain waiting state', (tester) async {
    await _pump(tester, _room(_view('dancing')));
    expect(find.byKey(const Key('games-waiting')), findsOneWidget);
  });

  testWidgets('dark theme at text scale 1.3 does not overflow', (
    tester,
  ) async {
    final last = {
      'team': 0,
      'actor_id': 'p1',
      'word': 'میز',
      'outcome': 'correct',
    };
    for (final view in [
      _view('ready'),
      _view('acting', withSecret: true),
      _view('result', last: last),
      _view('vote', last: last),
    ]) {
      await _pump(
        tester,
        _room(view, mine: ['p1', 'p2']),
        brightness: Brightness.dark,
      );
    }
    expect(tester.takeException(), isNull);
  });
}
