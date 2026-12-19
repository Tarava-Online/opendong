import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/features/games/chance_screen.dart';
import 'package:dongino/features/games/join_bar.dart' show showJoinBar;
import 'package:dongino/features/games/room_screen.dart';
import 'package:dongino/features/games/games_text.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/l10n/gen/app_localizations_fa.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

final _fa = AppLocalizationsFa();

List<Override> _overrides(FakeGamesRepository repo) => [
  currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
  gamesRepositoryProvider.overrideWithValue(repo),
  groupsApiProvider.overrideWithValue(
    GroupsApi(
      fakeDio(
        FakeAdapter(
          (r) => jsonBody(200, [personJson('p1', name: 'علی', isMe: true)]),
        ),
      ),
    ),
  ),
];

Room _room({
  required String game,
  String status = 'playing',
  int rev = 1,
  List<String> mine = const [],
  bool host = false,
  Map<String, Object?>? view,
  List<Map<String, Object?>>? players,
}) => parseRoom(
  roomJson(
    game: game,
    status: status,
    rev: rev,
    mine: mine,
    isHost: host,
    view: view,
    players: players,
    hostId: 'p2',
  ),
);

Map<String, Object?> _view(String game) => switch (game) {
  'chance' => {
    'phase': 'ready',
    'mode': 'wheel',
    'weights': [
      {'player_id': 'p1', 'weight': 100},
      {'player_id': 'p2', 'weight': 100},
    ],
    'ratings': {'yes': 0, 'no': 0, 'mine': <String, Object?>{}},
    'history': <Object?>[],
  },
  'truth_dare' => {'phase': 'choose', 'turn_player_id': 'p2'},
  _ => {'phase': 'prepare'},
};

Future<FakeGamesRepository> _open(WidgetTester tester, Room room) async {
  final repo = FakeGamesRepository(answer: room);
  await pumpGame(
    tester,
    const RoomScreen(roomId: 'r1'),
    // The podium of the end page is laid out for the normal text size.
    scale: 1.0,
    overrides: _overrides(repo),
  );
  repo.polls[0].answer(room);
  await tester.pump();
  // The people of this phone come from a (fake) request.
  await settleRequests(tester);
  return repo;
}

Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await settleRequests(tester);
}

void main() {
  group('the join bar of a running game', () {
    for (final game in ['truth_dare', 'chance']) {
      testWidgets('$game: a phone that is not playing joins at once', (
        tester,
      ) async {
        final repo = await _open(tester, _room(game: game, view: _view(game)));
        expect(find.byKey(const Key('join-bar')), findsOneWidget);
        expect(find.text(_fa.uxGamesJoinBarButton), findsOneWidget);
        await tapKey(tester, const Key('join-bar-button'));
        await settleRequests(tester);
        // The people of this phone (the member), not a guess.
        expect(repo.calls, ['join p1']);
        // This game takes late players: no «next round» note.
        expect(find.byKey(const Key('join-bar-next')), findsNothing);
        await _unmount(tester);
      });
    }

    testWidgets('pantomime: the note comes only after the server accepts', (
      tester,
    ) async {
      final repo = await _open(
        tester,
        _room(game: 'pantomime', view: _view('pantomime')),
      );
      expect(find.byKey(const Key('join-bar-button')), findsOneWidget);
      expect(find.byKey(const Key('join-bar-next')), findsNothing);
      await tapKey(tester, const Key('join-bar-button'));
      await settleRequests(tester);
      expect(repo.calls, ['join p1']);
      expect(find.byKey(const Key('join-bar-next')), findsOneWidget);
      expect(find.text(_fa.uxGamesJoinNextRound), findsOneWidget);
      expect(find.byKey(const Key('join-bar-button')), findsNothing);
      await _unmount(tester);
    });

    testWidgets('esm famil: a refusal shows the server text, no note', (
      tester,
    ) async {
      final repo = await _open(
        tester,
        _room(game: 'esm_famil', view: _view('esm_famil')),
      );
      const refusal = GamesException(GamesErrors.wrongPhase, statusCode: 409);
      repo.joinFailures.add(refusal);
      await tapKey(tester, const Key('join-bar-button'));
      await settleRequests(tester);
      expect(find.byKey(const Key('join-bar-next')), findsNothing);
      expect(find.byKey(const Key('join-bar-button')), findsOneWidget);
      expect(
        find.text(gamesErrorText(AppLocalizationsFa(), refusal)),
        findsOneWidget,
      );
      await _unmount(tester);
    });

    testWidgets('a player of the game and a finished room see no bar', (
      tester,
    ) async {
      await _open(
        tester,
        _room(game: 'chance', mine: ['p1'], view: _view('chance')),
      );
      expect(find.byKey(const Key('join-bar')), findsNothing);
      await _unmount(tester);

      // A finished room offers nothing (its page is the end page).
      for (final accepted in [false, true]) {
        expect(
          showJoinBar(
            _room(game: 'chance', status: 'finished'),
            accepted: accepted,
          ),
          isFalse,
        );
      }
      expect(
        showJoinBar(
          _room(game: 'chance', view: {..._view('chance'), 'phase': 'finished'}),
          accepted: false,
        ),
        isFalse,
      );
      expect(showJoinBar(_room(game: 'chance'), accepted: false), isTrue);
    });

    testWidgets('a room in the lobby has its own join card, not the bar', (
      tester,
    ) async {
      await _open(tester, _room(game: 'pantomime', status: 'lobby'));
      expect(find.byKey(const Key('join-bar')), findsNothing);
      expect(find.byKey(const Key('lobby-join')), findsOneWidget);
      await _unmount(tester);
    });
  });

  group('the lobby starts only the games that wait for the host', () {
    testWidgets('chance has no start button', (tester) async {
      await _open(
        tester,
        _room(game: 'chance', status: 'lobby', mine: ['p1'], host: true),
      );
      expect(find.byKey(const Key('lobby-start')), findsNothing);
      expect(find.text(_fa.gamesStart), findsNothing);
      expect(find.text(_fa.uxGamesStartAll), findsNothing);
      expect(find.byKey(const Key('lobby-auto')), findsOneWidget);
      await _unmount(tester);
    });

    testWidgets('truth or dare with one player waits for the second', (
      tester,
    ) async {
      await _open(
        tester,
        _room(
          game: 'truth_dare',
          status: 'lobby',
          mine: ['p1'],
          host: true,
          players: [playerJson('p1', name: 'علی')],
        ),
      );
      expect(find.byKey(const Key('lobby-start')), findsNothing);
      expect(find.text('منتظر بازیکن دوم'), findsOneWidget);
      expect(find.text(_fa.uxGamesWaitSecond), findsOneWidget);
      await _unmount(tester);
    });

    for (final game in ['pantomime', 'esm_famil']) {
      testWidgets('$game keeps the lobby and the button of the host', (
        tester,
      ) async {
        final repo = await _open(
          tester,
          _room(game: game, status: 'lobby', mine: ['p1'], host: true),
        );
        expect(find.text('همه آمدند، شروع کنیم'), findsOneWidget);
        await tapKey(tester, const Key('lobby-start'));
        await settleRequests(tester);
        expect(repo.calls, contains('start'));
        await _unmount(tester);
      });
    }

    testWidgets('pantomime: a guest of the host only waits', (tester) async {
      await _open(
        tester,
        _room(game: 'pantomime', status: 'lobby', mine: ['p1']),
      );
      expect(find.byKey(const Key('lobby-start')), findsNothing);
      expect(find.byKey(const Key('lobby-wait')), findsOneWidget);
      await _unmount(tester);
    });
  });

  group('chance: the turn owner', () {
    Map<String, Object?> chance(
      String phase, {
      String? turn,
      String mode = 'wheel',
    }) => {
      ..._view('chance'),
      'phase': phase,
      'mode': mode,
      'turn_id': turn,
      'picked_id': phase == 'shown' ? 'p2' : null,
    };

    Room room(
      Map<String, Object?> view, {
      List<String> mine = const ['p1'],
      bool host = false,
    }) => parseRoom(
      roomJson(
        game: 'chance',
        isHost: host,
        mine: mine,
        hostId: host ? 'p1' : 'p2',
        view: view,
        players: [
          playerJson('p1', name: 'علی'),
          playerJson('p2', name: 'رضا'),
        ],
      ),
    );

    Future<GameRig> pump(WidgetTester tester, Room r) async {
      final rig = GameRig();
      await pumpGame(
        tester,
        ChanceScreen(room: r, controller: rig.controller),
      );
      return rig;
    }

    testWidgets('the owner rolls; the others see whose turn it is', (
      tester,
    ) async {
      final rig = await pump(tester, room(chance('ready', turn: 'p1')));
      expect(find.byKey(const Key('ch-roll')), findsOneWidget);
      expect(find.byKey(const Key('ch-turn')), findsNothing);
      await tapKey(tester, const Key('ch-roll'));
      expect(rig.lastAction.type, 'roll');
      expect(rig.lastAction.playerId, 'p1');

      // Another player's turn: no button, but the name.
      await pump(tester, room(chance('ready', turn: 'p2')));
      expect(find.byKey(const Key('ch-roll')), findsNothing);
      expect(find.text('نوبت رضا'), findsOneWidget);
      expect(find.text(_fa.uxGamesTurnOf('رضا')), findsOneWidget);
    });

    testWidgets('the host may roll for any turn', (tester) async {
      final rig = await pump(
        tester,
        room(chance('ready', turn: 'p2'), host: true),
      );
      expect(find.byKey(const Key('ch-roll')), findsOneWidget);
      await tapKey(tester, const Key('ch-roll'));
      expect(rig.lastAction.playerId, 'p1');
    });

    testWidgets('the «next» button follows the same rule', (tester) async {
      await pump(tester, room(chance('shown', turn: 'p2')));
      expect(find.byKey(const Key('ch-next')), findsNothing);
      expect(find.text('نوبت رضا'), findsOneWidget);

      final rig = await pump(tester, room(chance('shown', turn: 'p1')));
      expect(find.byKey(const Key('ch-next')), findsOneWidget);
      await tapKey(tester, const Key('ch-next'));
      expect(rig.lastAction.type, 'next');
    });

    testWidgets('the dice have the same rule', (tester) async {
      await pump(tester, room(chance('ready', turn: 'p2', mode: 'dice')));
      expect(find.byKey(const Key('ch-roll')), findsNothing);
      expect(find.byKey(const Key('ch-turn')), findsOneWidget);
    });

    testWidgets('an older server without a turn leaves it to every phone', (
      tester,
    ) async {
      await pump(tester, room(chance('ready')));
      expect(find.byKey(const Key('ch-roll')), findsOneWidget);
      expect(find.byKey(const Key('ch-turn')), findsNothing);
    });
  });
}
