import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/features/games/end_screen.dart';
import 'package:dongino/features/games/lobby_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

/// Ali (p1, this phone) with the child Nika (p4); Reza (p2) is another phone.
List<Override> get _overrides => [
  currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
  groupsApiProvider.overrideWithValue(
    GroupsApi(
      fakeDio(
        FakeAdapter(
          (r) => jsonBody(200, [
            personJson('p1', name: 'علی', isMe: true),
            personJson('p2', name: 'رضا'),
            personJson(
              'p4',
              name: 'نیکا',
              kind: 'dependent',
              weight: 500,
              guardian: 'p1',
            ),
          ]),
        ),
      ),
    ),
  ),
];

Room _lobby({
  List<String> mine = const [],
  bool host = true,
  String game = 'pantomime',
  Map<String, Object?> options = const {},
  List<Map<String, Object?>>? players,
}) => parseRoom(
  roomJson(
    options: options,
    game: game,
    status: 'lobby',
    mine: mine,
    isHost: host,
    hostId: 'p1',
    players:
        players ??
        [
          playerJson('p1', name: 'علی', team: 0),
          playerJson('p2', name: 'رضا', team: 1),
          playerJson('p4', name: 'نیکا', dependent: true, band: 'adult'),
        ],
  ),
);

Future<GameRig> _pumpLobby(WidgetTester tester, Room room) async {
  final rig = GameRig();
  await pumpGame(
    tester,
    LobbyView(room: room, controller: rig.controller, groupId: 'g1'),
    overrides: _overrides,
  );
  // The people of the group come from a (fake) request.
  await tester.pump();
  await tester.pump();
  return rig;
}

void main() {
  testWidgets('join: me and my dependents are ticked, others are not offered', (
    tester,
  ) async {
    final rig = await _pumpLobby(tester, _lobby());
    expect(find.byKey(const Key('join-p1')), findsOneWidget);
    expect(find.byKey(const Key('join-p4')), findsOneWidget);
    expect(find.byKey(const Key('join-p2')), findsNothing);
    await tapKey(tester, const Key('lobby-join'));
    expect(rig.repo.calls, ['join p1,p4']);
  });

  testWidgets('join: a person can be left out', (tester) async {
    final rig = await _pumpLobby(tester, _lobby());
    await tapKey(tester, const Key('join-p4'));
    await tapKey(tester, const Key('lobby-join'));
    expect(rig.repo.calls, ['join p1']);
  });

  testWidgets('join: people who are in already are not offered again', (
    tester,
  ) async {
    await _pumpLobby(tester, _lobby(mine: ['p1', 'p4']));
    expect(find.byKey(const Key('lobby-join-card')), findsNothing);
  });

  testWidgets('teams: one tap changes the team of my own player', (
    tester,
  ) async {
    final rig = await _pumpLobby(tester, _lobby(mine: ['p1', 'p4']));
    await tapKey(tester, const Key('team-p1-1'));
    expect(rig.repo.calls, ['patch p1 {team: 1}']);
    await tapKey(tester, const Key('team-p1-none'));
    expect(rig.repo.calls.last, 'patch p1 {team: null}');
  });

  testWidgets('teams: only pantomime has teams', (tester) async {
    await _pumpLobby(tester, _lobby(mine: ['p1'], game: 'chance'));
    expect(find.byKey(const Key('team-p1-0')), findsNothing);
  });

  testWidgets('bands: a dependent gets four choices with an explanation', (
    tester,
  ) async {
    final rig = await _pumpLobby(tester, _lobby(mine: ['p1', 'p4']));
    for (final band in Bands.choices) {
      expect(find.byKey(Key('band-p4-$band')), findsOneWidget);
    }
    // Members have no band choice.
    expect(find.byKey(const Key('band-p1-child')), findsNothing);
    expect(textOf(tester, const Key('band-hint-p4')), contains('عادی'));
    await tapKey(tester, const Key('band-p4-child'));
    expect(rig.repo.calls, ['patch p4 {band: child}']);
  });

  testWidgets('bands: the hint follows the band of the player', (
    tester,
  ) async {
    await _pumpLobby(
      tester,
      _lobby(
        mine: ['p1', 'p4'],
        players: [
          playerJson('p1', name: 'علی', team: 0),
          playerJson('p4', name: 'نیکا', dependent: true, band: 'small'),
        ],
      ),
    );
    expect(textOf(tester, const Key('band-hint-p4')), contains('دو برابر'));
  });

  testWidgets('bands: the host cannot change the level of a child', (
    tester,
  ) async {
    final rig = await _pumpLobby(tester, _lobby(mine: ['p1']));
    for (final band in Bands.choices) {
      await tapKey(tester, Key('band-p4-$band'));
    }
    expect(rig.repo.calls, isEmpty);
  });

  testWidgets('bands: a refused change says that it is for the guardian', (
    tester,
  ) async {
    final rig = await _pumpLobby(tester, _lobby(mine: ['p1', 'p4']));
    rig.repo.patchFailure = const GamesException(
      GamesErrors.notAllowed,
      statusCode: 403,
    );
    await tapKey(tester, const Key('band-p4-teen'));
    await tester.pump();
    expect(rig.repo.calls, ['patch p4 {band: teen}']);
    expect(find.textContaining('فقط سرپرستش'), findsOneWidget);
  });

  testWidgets('nokhodi: the switch is sent', (tester) async {
    final rig = await _pumpLobby(tester, _lobby(mine: ['p1', 'p4']));
    await tapKey(tester, const Key('nokhodi-p4'));
    expect(rig.repo.calls, ['patch p4 {nokhodi: true}']);
  });

  testWidgets('guest: a name and a level are sent', (tester) async {
    final rig = await _pumpLobby(tester, _lobby(mine: ['p1']));
    await tapKey(tester, const Key('lobby-guest'));
    await tester.pumpAndSettle();
    await tapKey(tester, const Key('guest-save')); // a name is needed
    expect(rig.repo.calls, isEmpty);
    await tester.enterText(find.byKey(const Key('guest-name')), ' مینا ');
    await tapKey(tester, const Key('guest-band-teen'));
    await tapKey(tester, const Key('guest-save'));
    await tester.pumpAndSettle();
    expect(rig.repo.calls, ['guest مینا teen']);
  });

  testWidgets('guest: only a phone that plays here can add one', (
    tester,
  ) async {
    await _pumpLobby(tester, _lobby());
    expect(find.byKey(const Key('lobby-guest')), findsNothing);
  });

  testWidgets('guest: the phone that brought them can take them out', (
    tester,
  ) async {
    List<Map<String, Object?>> players() => [
      playerJson('p1', name: 'علی'),
      playerJson('x1', name: 'مینا', dependent: true, guest: true),
    ];
    final rig = await _pumpLobby(
      tester,
      _lobby(mine: ['p1', 'x1'], players: players()),
    );
    expect(find.text('مهمان'), findsOneWidget);
    await tapKey(tester, const Key('guest-remove-x1'));
    expect(rig.repo.calls, ['leave x1']);
    await _pumpLobby(tester, _lobby(mine: ['p1'], players: players()));
    expect(find.byKey(const Key('guest-remove-x1')), findsNothing);
  });

  testWidgets('driver: the switch is there for the dice only', (tester) async {
    final rig = await _pumpLobby(
      tester,
      _lobby(mine: ['p1'], game: 'chance', options: {'mode': 'dice'}),
    );
    await tapKey(tester, const Key('driver-p1'));
    expect(rig.repo.calls, ['patch p1 {driver: true}']);
    await _pumpLobby(
      tester,
      _lobby(mine: ['p1'], game: 'chance', options: {'mode': 'wheel'}),
    );
    expect(find.byKey(const Key('driver-p1')), findsNothing);
  });

  testWidgets('another phone cannot change my player; the host can', (
    tester,
  ) async {
    final rig = await _pumpLobby(
      tester,
      _lobby(mine: ['p1'], host: false),
    );
    await tapKey(tester, const Key('team-p2-0'));
    expect(rig.repo.calls, isEmpty);
    // The host changes the team of Reza.
    final hostRig = await _pumpLobby(tester, _lobby(mine: ['p1']));
    await tapKey(tester, const Key('team-p2-0'));
    expect(hostRig.repo.calls, ['patch p2 {team: 0}']);
  });

  testWidgets('start: only the host starts, the others wait for the host', (
    tester,
  ) async {
    final rig = await _pumpLobby(tester, _lobby(mine: ['p1']));
    await tapKey(tester, const Key('lobby-start'));
    expect(rig.repo.calls.last, 'start');
    await _pumpLobby(tester, _lobby(mine: ['p2'], host: false));
    expect(find.byKey(const Key('lobby-start')), findsNothing);
    expect(find.byKey(const Key('lobby-wait')), findsOneWidget);
  });

  testWidgets('a player who left is shown but has no controls', (tester) async {
    await _pumpLobby(
      tester,
      _lobby(
        mine: ['p1'],
        players: [
          playerJson('p1', name: 'علی', team: 0),
          playerJson('p2', name: 'رضا', left: true),
        ],
      ),
    );
    expect(find.byKey(const Key('player-p2')), findsOneWidget);
    expect(find.byKey(const Key('nokhodi-p2')), findsNothing);
    expect(find.byKey(const Key('team-p2-0')), findsNothing);
  });

  testWidgets('lobby in dark theme at scale 1.3 does not overflow', (
    tester,
  ) async {
    final rig = GameRig();
    await pumpGame(
      tester,
      LobbyView(
        room: _lobby(mine: ['p1', 'p4']),
        controller: rig.controller,
        groupId: 'g1',
      ),
      overrides: _overrides,
      brightness: Brightness.dark,
    );
    await tester.pump();
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  group('end', () {
    Room finished({bool host = true, Map<String, Object?>? view}) => parseRoom(
      roomJson(
        game: 'pantomime',
        status: 'finished',
        isHost: host,
        view: view,
        players: [
          playerJson('p1', name: 'علی', team: 0, score: 3),
          playerJson('p2', name: 'رضا', team: 1, score: 5),
        ],
      ),
    );

    Map<String, Object?> ptView(List<int> scores) => {
      'phase': 'finished',
      'round': 2,
      'rounds': 2,
      'team': null,
      'actor_id': null,
      'team_scores': scores,
      'vote': {'yes': 0, 'no': 0, 'voters': 0, 'mine': <String, Object?>{}},
    };

    Future<(GameRig, List<int>)> pumpEnd(
      WidgetTester tester,
      Room room,
    ) async {
      final rig = GameRig();
      final backs = <int>[];
      await pumpGame(
        tester,
        EndView(
          room: room,
          controller: rig.controller,
          onBack: () => backs.add(1),
        ),
      );
      return (rig, backs);
    }

    testWidgets('scores are listed, best first, and the host plays again', (
      tester,
    ) async {
      final (rig, _) = await pumpEnd(tester, finished());
      final first = tester.getTopLeft(find.byKey(const Key('end-score-p2')));
      final second = tester.getTopLeft(find.byKey(const Key('end-score-p1')));
      expect(first.dy, lessThan(second.dy));
      await tapKey(tester, const Key('end-again'));
      expect(rig.repo.calls, ['again']);
    });

    testWidgets('pantomime shows the winning team', (tester) async {
      await pumpEnd(tester, finished(view: ptView([3, 5])));
      expect(find.byKey(const Key('team-score-1')), findsOneWidget);
      final team2 = textOf(tester, const Key('end-headline'));
      await pumpEnd(tester, finished(view: ptView([5, 3])));
      final team1 = textOf(tester, const Key('end-headline'));
      expect(team1, isNot(team2));
      expect(team1, contains('برنده'));
      await pumpEnd(tester, finished(view: ptView([4, 4])));
      expect(textOf(tester, const Key('end-headline')), contains('مساوی'));
    });

    testWidgets('the others wait for the host and can go back', (
      tester,
    ) async {
      final (rig, backs) = await pumpEnd(tester, finished(host: false));
      expect(find.byKey(const Key('end-again')), findsNothing);
      expect(find.byKey(const Key('end-wait')), findsOneWidget);
      await tapKey(tester, const Key('end-back'));
      expect(backs, [1]);
      expect(rig.repo.calls, isEmpty);
    });
  });
}
