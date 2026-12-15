import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/features/games/room_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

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
  String game = 'pantomime',
  String status = 'lobby',
  int rev = 1,
  Map<String, Object?>? view,
  List<String> mine = const ['p1'],
  bool host = true,
}) => parseRoom(
  roomJson(
    game: game,
    status: status,
    rev: rev,
    view: view,
    mine: mine,
    isHost: host,
  ),
);

Future<FakeGamesRepository> _open(WidgetTester tester) async {
  final repo = FakeGamesRepository();
  await pumpGame(
    tester,
    const RoomScreen(roomId: 'r1'),
    overrides: _overrides(repo),
  );
  return repo;
}

/// Unmounts the screen so that its timers are cancelled.
Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await settleRequests(tester);
}

void main() {
  testWidgets('it polls and shows the lobby of a new room', (tester) async {
    final repo = await _open(tester);
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    expect(repo.polls, hasLength(1));
    expect(repo.polls.single.afterRev, isNull);

    repo.polls[0].answer(_room());
    await tester.pump();
    expect(find.byKey(const Key('lobby-start')), findsOneWidget);
    // The next poll waits with the revision.
    expect(repo.polls, hasLength(2));
    expect(repo.polls[1].afterRev, 1);
    await _unmount(tester);
  });

  testWidgets('the screen follows the status of the room', (tester) async {
    final repo = await _open(tester);
    repo.polls[0].answer(_room());
    await tester.pump();
    repo.polls[1].answer(
      _room(
        status: 'playing',
        rev: 2,
        view: {
          'phase': 'ready',
          'round': 1,
          'rounds': 2,
          'team': 0,
          'actor_id': 'p1',
          'team_scores': [0, 0],
        },
      ),
    );
    await tester.pump();
    expect(find.byKey(const Key('pt-ready-text')), findsOneWidget);

    repo.polls[2].answer(_room(status: 'finished', rev: 3));
    await tester.pump();
    expect(find.byKey(const Key('end-again')), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('every game has its screen', (tester) async {
    final Map<String, (Map<String, Object?>, String)> cases = {
      'truth_dare': ({'phase': 'choose', 'player_id': 'p1'}, 'td-truth'),
      'esm_famil': (
        {
          'phase': 'write',
          'round': 1,
          'rounds': 1,
          'letter': 'س',
          'columns': ['name'],
        },
        'ef-letter',
      ),
      'chance': ({'phase': 'ready', 'mode': 'wheel'}, 'ch-roll'),
    };
    for (final entry in cases.entries) {
      final (view, key) = entry.value;
      final repo = await _open(tester);
      repo.polls[0].answer(
        _room(game: entry.key, status: 'playing', view: view),
      );
      await tester.pump();
      expect(find.byKey(Key(key)), findsOneWidget, reason: entry.key);
      await _unmount(tester);
    }
  });

  testWidgets('an unknown game asks for an update', (tester) async {
    final repo = await _open(tester);
    repo.polls[0].answer(
      _room(game: 'quiz', status: 'playing', view: {'phase': 'q1'}),
    );
    await tester.pump();
    expect(find.byKey(const Key('room-update')), findsOneWidget);
    expect(find.byKey(const Key('room-back')), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('an unknown status is a plain waiting state', (tester) async {
    final repo = await _open(tester);
    repo.polls[0].answer(_room(status: 'paused'));
    await tester.pump();
    expect(find.byKey(const Key('games-waiting')), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('a room that is gone says so', (tester) async {
    final repo = await _open(tester);
    repo.polls[0].answer(_room());
    await tester.pump();
    repo.polls[1].fail(const GamesException(GamesErrors.notFound));
    await tester.pump();
    expect(find.byKey(const Key('room-gone')), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('a lost connection shows a strip and keeps the room', (
    tester,
  ) async {
    final repo = await _open(tester);
    repo.polls[0].answer(_room());
    await tester.pump();
    repo.polls[1].fail(const GamesException(GamesErrors.network));
    await tester.pump();
    expect(find.byKey(const Key('room-offline')), findsOneWidget);
    expect(find.byKey(const Key('lobby-start')), findsOneWidget);
    // The loop tries again after half a second and the strip goes.
    await tester.pump(const Duration(milliseconds: 500));
    repo.polls[2].answer(_room(rev: 2));
    await settleRequests(tester);
    expect(find.byKey(const Key('room-offline')), findsNothing);
    await _unmount(tester);
  });

  testWidgets('the poll stops in the background and restarts in front', (
    tester,
  ) async {
    final repo = await _open(tester);
    repo.polls[0].answer(_room());
    await tester.pump();
    expect(repo.polls, hasLength(2));

    for (final state in [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    repo.polls[1].answer(_room(rev: 2));
    await tester.pump(const Duration(seconds: 5));
    expect(repo.polls, hasLength(2));

    for (final state in [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    expect(repo.polls, hasLength(3));
    expect(repo.polls[2].afterRev, isNull);
    await _unmount(tester);
  });

  testWidgets('the menu leaves the room; the host can also close it', (
    tester,
  ) async {
    final repo = await _open(tester);
    repo.polls[0].answer(_room());
    await tester.pump();
    await tester.tap(find.byKey(const Key('room-menu')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('بستن اتاق'), findsOneWidget);
    await tester.tap(find.text('خروج از اتاق'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(repo.calls, ['leave']);
    await _unmount(tester);
  });

  testWidgets('a member who is not the host cannot close the room', (
    tester,
  ) async {
    final repo = await _open(tester);
    repo.polls[0].answer(_room(host: false));
    await tester.pump();
    await tester.tap(find.byKey(const Key('room-menu')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('بستن اتاق'), findsNothing);
    expect(find.text('خروج از اتاق'), findsOneWidget);
    await _unmount(tester);
  });
}
