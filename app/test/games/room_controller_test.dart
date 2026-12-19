import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/room_controller.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';

const _network = GamesException(GamesErrors.network);

/// A controller on fake time. Tests move the local clock by hand; [local] is
/// what the phone's clock says.
class _Rig {
  _Rig({Room? answer}) : repo = FakeGamesRepository(answer: answer) {
    var n = 0;
    controller = RoomController(
      repository: repo,
      groupId: 'g1',
      roomId: 'r1',
      clock: () => local,
      newId: () => 'id-${++n}',
    );
  }

  final FakeGamesRepository repo;
  late final RoomController controller;
  int local = 1000;
}

Room _room({int rev = 1, int? deadline, int now = fixtureNow}) =>
    parseRoom(roomJson(rev: rev, deadline: deadline, now: now));

/// Lets the microtasks of fake time run, then waits for [future].
Future<T> _done<T>(WidgetTester tester, Future<T> future) async {
  await tester.pump();
  return future;
}

void main() {
  test('backoff grows and stops at ten seconds', () {
    expect(
      [for (var i = 1; i <= 8; i++) RoomController.backoff(i).inMilliseconds],
      [500, 1000, 2000, 4000, 8000, 10000, 10000, 10000],
    );
  });

  testWidgets('the loop reads the room, then waits with the revision', (
    tester,
  ) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();
    expect(rig.repo.polls, hasLength(1));
    expect(rig.repo.polls.single.afterRev, isNull);
    expect(rig.repo.polls.single.wait, 0);

    rig.repo.polls[0].answer(_room(rev: 3));
    await tester.pump();
    expect(rig.controller.room!.rev, 3);
    // One request at a time: exactly one new poll, with the long wait.
    expect(rig.repo.polls, hasLength(2));
    expect(rig.repo.polls[1].afterRev, 3);
    expect(rig.repo.polls[1].wait, 20);

    rig.controller.stop();
    await tester.pump();
  });

  testWidgets('a 204 asks again; a fast one waits a second first', (
    tester,
  ) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();
    rig.repo.polls[0].answer(_room(rev: 1));
    await tester.pump();
    expect(rig.repo.polls, hasLength(2));

    // The local clock did not move: an instant answer.
    rig.repo.polls[1].answer(null);
    await tester.pump();
    expect(rig.repo.polls, hasLength(2));
    await tester.pump(const Duration(milliseconds: 1000));
    expect(rig.repo.polls, hasLength(3));
    expect(rig.repo.polls[2].afterRev, 1);

    // A real long wait asks again at once.
    rig.local += 20000;
    rig.repo.polls[2].answer(null);
    await tester.pump();
    expect(rig.repo.polls, hasLength(4));

    rig.controller.stop();
    await tester.pump();
  });

  testWidgets('an older revision never replaces a newer one', (tester) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();
    rig.repo.polls[0].answer(_room(rev: 5));
    await tester.pump();
    // The answer of an action that was slower than the poll.
    rig.repo.answer = _room(rev: 4);
    await _done(tester, rig.controller.act('p1', 'begin'));
    expect(rig.controller.room!.rev, 5);

    rig.repo.polls[1].answer(_room(rev: 6));
    await tester.pump();
    expect(rig.controller.room!.rev, 6);

    rig.controller.stop();
    await tester.pump();
  });

  testWidgets('errors back off 0.5 s, 1 s, 2 s and the loop recovers', (
    tester,
  ) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();

    rig.repo.polls[0].fail(_network);
    await tester.pump();
    expect(rig.controller.state.offline, isTrue);
    expect(rig.repo.polls, hasLength(1));
    await tester.pump(const Duration(milliseconds: 499));
    expect(rig.repo.polls, hasLength(1));
    await tester.pump(const Duration(milliseconds: 1));
    expect(rig.repo.polls, hasLength(2));

    rig.repo.polls[1].fail(_network);
    await tester.pump(const Duration(milliseconds: 999));
    expect(rig.repo.polls, hasLength(2));
    await tester.pump(const Duration(milliseconds: 1));
    expect(rig.repo.polls, hasLength(3));

    rig.repo.polls[2].fail(const GamesException('unknown', statusCode: 500));
    await tester.pump(const Duration(milliseconds: 1999));
    expect(rig.repo.polls, hasLength(3));
    await tester.pump(const Duration(milliseconds: 1));
    expect(rig.repo.polls, hasLength(4));

    rig.repo.polls[3].answer(_room(rev: 2));
    await tester.pump();
    expect(rig.controller.state.offline, isFalse);
    // The failures start from the beginning again.
    rig.repo.polls[4].fail(_network);
    await tester.pump(const Duration(milliseconds: 500));
    expect(rig.repo.polls, hasLength(6));

    rig.controller.stop();
    await tester.pump(const Duration(seconds: 20));
  });

  testWidgets('a missing room ends the loop and is reported', (tester) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();
    rig.repo.polls[0].fail(const GamesException(GamesErrors.notFound));
    await tester.pump();
    expect(rig.controller.state.gone, isTrue);
    await tester.pump(const Duration(seconds: 30));
    expect(rig.repo.polls, hasLength(1));
    rig.controller.stop();
  });

  testWidgets('stop ends the loop; the answer of a stale poll is dropped', (
    tester,
  ) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();
    rig.repo.polls[0].answer(_room(rev: 1));
    await tester.pump();
    rig.controller.stop();
    rig.repo.polls[1].answer(_room(rev: 2));
    await tester.pump(const Duration(seconds: 5));
    expect(rig.controller.room!.rev, 1);
    expect(rig.repo.polls, hasLength(2));

    // Back in the foreground: a plain read first.
    rig.controller.start();
    await tester.pump();
    expect(rig.repo.polls, hasLength(3));
    expect(rig.repo.polls[2].afterRev, isNull);
    rig.controller.stop();
  });

  testWidgets('the clock is corrected by the time of the server', (
    tester,
  ) async {
    final rig = _Rig();
    rig.local = 1000;
    rig.controller.start();
    await tester.pump();
    // The server is exactly 10 s ahead of this phone.
    rig.repo.polls[0].answer(_room(now: 11000, deadline: 16000));
    await tester.pump();
    expect(rig.controller.serverNow(), 11000);
    expect(rig.controller.remainingMs(16000), 5000);
    rig.local = 3000;
    expect(rig.controller.serverNow(), 13000);
    expect(rig.controller.remainingMs(16000), 3000);
    rig.local = 20000;
    expect(rig.controller.remainingMs(16000), 0);
    expect(rig.controller.remainingMs(null), 0);

    rig.controller.stop();
    await tester.pump();
  });

  testWidgets('the room is read again when the countdown ends', (
    tester,
  ) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();
    // Deadline 5 s after the server time of the answer.
    rig.repo.polls[0].answer(_room(now: 1000, deadline: 6000));
    await tester.pump();
    expect(rig.repo.polls, hasLength(2));
    expect(rig.repo.polls[1].wait, 20);

    await tester.pump(const Duration(milliseconds: 4000));
    expect(rig.repo.polls, hasLength(2));
    // The local clock follows the fake time.
    rig.local += 5300;
    await tester.pump(const Duration(milliseconds: 1300));
    expect(rig.repo.polls, hasLength(3));
    expect(rig.repo.polls[2].afterRev, isNull);

    // The server moved on: no deadline, no more countdown.
    rig.repo.polls[2].answer(_room(rev: 2));
    await tester.pump(const Duration(seconds: 10));
    expect(rig.repo.polls, hasLength(4));
    expect(rig.repo.polls[3].afterRev, 2);

    rig.controller.stop();
    await tester.pump();
  });

  testWidgets('an action is repeated with the same id after a network failure', (
    tester,
  ) async {
    final rig = _Rig();
    rig.repo.failures.addAll([_network, _network, null]);
    final future = rig.controller.act('p1', 'correct', data: {'x': 1});
    await tester.pump();
    expect(rig.repo.actions, hasLength(1));
    await tester.pump(const Duration(milliseconds: 500));
    expect(rig.repo.actions, hasLength(2));
    await tester.pump(const Duration(milliseconds: 1000));
    expect(rig.repo.actions, hasLength(3));
    expect(await future, isNull);
    expect({for (final a in rig.repo.actions) a.actionId}, {'id-1'});
    expect(rig.repo.actions.last.type, 'correct');
    expect(rig.repo.actions.last.playerId, 'p1');
    expect(rig.repo.actions.last.data, {'x': 1});

    // The next action is a new one.
    await _done(tester, rig.controller.act('p1', 'skip'));
    expect(rig.repo.actions.last.actionId, 'id-2');
    expect(rig.controller.state.busy, 0);
  });

  testWidgets('a refused action is not repeated', (tester) async {
    final rig = _Rig();
    rig.repo.failures.add(
      const GamesException(GamesErrors.wrongPhase, statusCode: 409),
    );
    final error = await _done(tester, rig.controller.act('p1', 'begin'));
    expect(error!.code, GamesErrors.wrongPhase);
    expect(rig.repo.actions, hasLength(1));
    expect(rig.controller.state.busy, 0);
  });

  testWidgets('an action gives up after the attempts and reports the error', (
    tester,
  ) async {
    final rig = _Rig();
    rig.repo.failures.addAll(List.filled(10, _network));
    final future = rig.controller.act('p1', 'begin');
    await tester.pump(const Duration(seconds: 60));
    final error = await future;
    expect(error!.isNetwork, isTrue);
    expect(rig.repo.actions, hasLength(6));
    expect({for (final a in rig.repo.actions) a.actionId}, hasLength(1));
  });

  testWidgets('an action for a deleted room marks it gone', (tester) async {
    final rig = _Rig();
    rig.repo.failures.add(
      const GamesException(GamesErrors.notFound, statusCode: 404),
    );
    await _done(tester, rig.controller.act('p1', 'begin'));
    expect(rig.controller.state.gone, isTrue);
  });

  testWidgets('an action takes the room it answers', (tester) async {
    final rig = _Rig(answer: _room(rev: 9));
    await _done(tester, rig.controller.act('p1', 'begin'));
    expect(rig.controller.room!.rev, 9);
  });
}
