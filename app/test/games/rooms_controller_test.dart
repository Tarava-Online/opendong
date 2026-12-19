import 'dart:async';

import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/rooms_controller.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';

RoomSummary _room(String id) => RoomSummary.fromJson({
  'id': id,
  'game': 'chance',
  'level': 'family',
  'status': 'lobby',
  'host_id': 'p1',
  'player_count': 1,
  'joined': false,
  'options': {'mode': 'dice'},
});

/// A controller on fake time: the waits are recorded, never slept.
class _Rig {
  _Rig({int fallbackSeconds = 15, this.hold = false}) {
    controller = RoomsListController(
      repository: repo,
      groupId: 'g1',
      clock: () => local,
      delay: (d) {
        waits.add(d);
        if (!hold) return Future<void>.value();
        // The test decides when the wait is over.
        final gate = Completer<void>();
        held.add(gate);
        return gate.future;
      },
      fallbackSeconds: fallbackSeconds,
      onAnswer: answers.add,
    );
  }

  final FakeGamesRepository repo = FakeGamesRepository();
  late final RoomsListController controller;
  final List<RoomsAnswer> answers = [];
  final List<Duration> waits = [];
  final bool hold;
  final List<Completer<void>> held = [];
  int local = 1000;
}

void main() {
  testWidgets('it reads the list, then waits with the token', (tester) async {
    final rig = _Rig();
    rig.repo.roomList = [_room('a')];
    rig.controller.start();
    await tester.pump();
    expect(rig.repo.roomPolls.first.afterToken, isNull);
    expect(rig.repo.roomPolls.first.wait, 0);
    expect(rig.answers.single.rooms.single.id, 'a');
    expect(rig.controller.token, 't0');

    // One request at a time, now a long one with the token.
    expect(rig.repo.roomPolls, hasLength(2));
    expect(rig.repo.roomPolls[1].afterToken, 't0');
    expect(rig.repo.roomPolls[1].wait, 20);

    rig.repo.roomPolls[1].answer([_room('a'), _room('b')], 't1');
    await tester.pump();
    expect(rig.answers.last.rooms, hasLength(2));
    expect(rig.repo.roomPolls[2].afterToken, 't1');
    rig.controller.stop();
  });

  testWidgets('a 204 asks again with the same token', (tester) async {
    final rig = _Rig();
    rig.controller.start(token: 't5');
    await tester.pump();
    // The token the screen has is used at once: no plain read.
    expect(rig.repo.roomPolls.single.afterToken, 't5');

    rig.repo.roomPolls[0].unchanged();
    await tester.pump();
    expect(rig.answers, isEmpty);
    expect(rig.repo.roomPolls[1].afterToken, 't5');
    // An answer that came at once is followed by a second of rest.
    expect(rig.waits, [const Duration(seconds: 1)]);
    rig.controller.stop();
  });

  testWidgets('a slow 204 asks again without resting', (tester) async {
    final rig = _Rig();
    rig.controller.start(token: 't5');
    await tester.pump();
    rig.local += 20000;
    rig.repo.roomPolls[0].unchanged();
    await tester.pump();
    expect(rig.waits, isEmpty);
    expect(rig.repo.roomPolls, hasLength(2));
    rig.controller.stop();
  });

  testWidgets('a server without tokens is read again every 15 seconds', (
    tester,
  ) async {
    final rig = _Rig(hold: true)..repo.roomsToken = null;
    rig.controller.start();
    await tester.pump();
    expect(rig.answers, hasLength(1));
    expect(rig.waits, [const Duration(seconds: 15)]);
    expect(rig.repo.roomPolls, hasLength(1));

    rig.held.single.complete();
    await tester.pump();
    // A plain read again, never a long poll the server cannot hold.
    expect(rig.repo.roomPolls, hasLength(2));
    expect(rig.repo.roomPolls.every((p) => p.afterToken == null), isTrue);
    expect(rig.answers, hasLength(2));
    rig.controller.stop();
  });

  testWidgets('stop drops the waiting request and start reads afresh', (
    tester,
  ) async {
    final rig = _Rig();
    rig.controller.start();
    await tester.pump();
    final waiting = rig.repo.roomPolls[1];
    expect(waiting.cancelled, isFalse);

    rig.controller.stop();
    await tester.pump();
    expect(waiting.cancelled, isTrue);
    expect(rig.controller.active, isFalse);
    // Its late answer changes nothing and starts nothing.
    waiting.answer([_room('late')], 't9');
    await tester.pump();
    expect(rig.answers, hasLength(1));
    expect(rig.repo.roomPolls, hasLength(2));

    rig.controller.start();
    await tester.pump();
    expect(rig.repo.roomPolls[2].afterToken, isNull);
    expect(rig.controller.active, isTrue);
    rig.controller.stop();
  });

  testWidgets('a failed request waits and tries again', (tester) async {
    final rig = _Rig();
    rig.controller.start(token: 't1');
    await tester.pump();
    rig.repo.roomPolls[0].completer.completeError(
      const GamesException(GamesErrors.network),
    );
    await tester.pump();
    expect(rig.waits, [const Duration(seconds: 1)]);
    expect(rig.repo.roomPolls, hasLength(2));

    rig.repo.roomPolls[1].completer.completeError(
      const GamesException(GamesErrors.network),
    );
    await tester.pump();
    expect(rig.waits.last, const Duration(seconds: 2));
    rig.controller.stop();
  });

  testWidgets('a group that is gone ends the loop', (tester) async {
    final rig = _Rig();
    rig.controller.start(token: 't1');
    await tester.pump();
    rig.repo.roomPolls[0].completer.completeError(
      const GamesException(GamesErrors.notFound),
    );
    await tester.pump();
    expect(rig.repo.roomPolls, hasLength(1));
    rig.controller.dispose();
  });
}
