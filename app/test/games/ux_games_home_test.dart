import 'package:dongino/api/group_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/features/games/games_home_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/l10n/gen/app_localizations_fa.dart';
import 'package:dongino/ledger/ledger_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

final _fa = AppLocalizationsFa();

GamesHome _home({bool canOpen = true}) => GamesHome.fromJson({
  'can_open': canOpen,
  'games': [
    {
      'game': 'pantomime',
      'levels': ['family', 'friends'],
      'min_players': 4,
      'max_players': 20,
    },
    {
      'game': 'truth_dare',
      'levels': ['family', 'friends'],
      'min_players': 2,
      'max_players': 20,
    },
    {
      'game': 'esm_famil',
      'levels': ['family'],
      'min_players': 2,
      'max_players': 20,
    },
    {
      'game': 'chance',
      'levels': ['family', 'friends'],
      'min_players': 1,
      'max_players': 30,
    },
  ],
});

RoomSummary _summary(
  String id, {
  String game = 'chance',
  String? mode = 'dice',
  bool joined = false,
  bool invited = false,
  String? name,
  String host = 'سارا',
  String status = 'lobby',
  bool withNewFields = true,
}) => RoomSummary.fromJson({
  'id': id,
  'game': game,
  'level': 'family',
  'status': status,
  'host_id': 'p9',
  'player_count': 3,
  'joined': joined,
  if (withNewFields) ...{
    'options': {'mode': ?mode},
    'name': name,
    'invited': invited,
    'host_name': host,
  },
});

class _Rig {
  _Rig(this.repo, this.opened);

  final FakeGamesRepository repo;
  final List<String> opened;
}

/// The games home on a fake repository. [onOpen] sees the room that opens;
/// by default it only records it.
Future<_Rig> _pump(
  WidgetTester tester, {
  List<RoomSummary> rooms = const [],
  GamesHome? home,
  void Function(BuildContext context, String id)? onOpen,
  String? token = 't0',
}) async {
  final repo = FakeGamesRepository()
    ..homeAnswer = home ?? _home()
    ..roomList = rooms
    ..roomsToken = token;
  final opened = <String>[];
  final List<Override> overrides = [
    authControllerProvider.overrideWith(SignedInAuthController.new),
    currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
    gamesRepositoryProvider.overrideWithValue(repo),
    billingClientProvider.overrideWithValue(FakeBillingClient()),
    myGamePeopleProvider('g1').overrideWith(
      (ref) async => [Person.fromJson(personJson('p1', name: 'علی', isMe: true))],
    ),
    groupPeopleProvider.overrideWith(
      (ref) async => [
        Person.fromJson(personJson('p1', name: 'علی', isMe: true)),
        Person.fromJson(personJson('p2', name: 'رضا')),
        Person.fromJson(personJson('p3', name: 'نیکا', kind: 'dependent', guardian: 'p1')),
        Person.fromJson(personJson('p4', name: null)),
        Person.fromJson(personJson('p5', name: 'مینا')),
      ],
    ),
  ];
  await pumpGame(
    tester,
    Builder(
      builder: (context) => GamesHomeScreen(
        onOpenRoom: (id) {
          opened.add(id);
          onOpen?.call(context, id);
        },
        onOpenPurchase: () {},
        onOpenGift: () {},
      ),
    ),
    overrides: overrides,
  );
  for (var i = 0; i < 4; i++) {
    await tester.pump();
  }
  return _Rig(repo, opened);
}

/// Unmounts the screen so that its timers are cancelled.
Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await settleRequests(tester);
}

Future<void> _openSetup(WidgetTester tester, Key tile) async {
  await tapKey(tester, tile);
  await tester.pump(const Duration(milliseconds: 400));
}

void main() {
  group('the list of open rooms', () {
    testWidgets('sits above the tiles, invited rooms first, with cards', (
      tester,
    ) async {
      await _pump(
        tester,
        rooms: [
          _summary('r1', game: 'pantomime', mode: null, name: 'شام جمعه'),
          _summary('r2', mode: 'dice', joined: true),
          _summary('r3', mode: 'wheel', invited: true, host: 'مینا'),
        ],
      );
      double top(String key) =>
          tester.getTopLeft(find.byKey(Key(key))).dy;
      // Above the grid.
      expect(top('room-r1'), lessThan(top('games-grid')));
      expect(top('room-r2'), lessThan(top('games-grid')));
      // The invited room comes first and says so.
      expect(top('room-r3'), lessThan(top('room-r1')));
      expect(top('room-r3'), lessThan(top('room-r2')));
      expect(find.byKey(const Key('room-invited-r3')), findsOneWidget);
      expect(find.text(_fa.uxGamesInvitedBadge), findsOneWidget);
      expect(find.byKey(const Key('room-invited-r1')), findsNothing);
      // Title: the name, else the game (of the mode) and the host.
      String title(String id) =>
          tester.widget<Text>(find.byKey(Key('room-title-$id'))).data!;
      expect(title('r1'), 'شام جمعه');
      expect(title('r2'), 'قهوه‌چی • سارا');
      expect(title('r3'), 'چرخ شانس • مینا');
      // Each card has the picture of its game.
      expect(find.byKey(const Key('room-tile-r2')), findsOneWidget);
      // Join when not in the room, continue when in it.
      expect(find.byKey(const Key('room-join-r1')), findsOneWidget);
      expect(find.byKey(const Key('room-join-r3')), findsOneWidget);
      expect(find.byKey(const Key('room-continue-r2')), findsOneWidget);
      expect(find.byKey(const Key('room-join-r2')), findsNothing);
      expect(find.text(_fa.uxGamesJoin), findsNWidgets(2));
      // The host shows even when the host named the room.
      expect(find.textContaining('سارا'), findsWidgets);
      await _unmount(tester);
    });

    testWidgets('two chance rooms show their own mode titles', (tester) async {
      await _pump(
        tester,
        rooms: [
          _summary('a', mode: 'qahvechi'),
          _summary('b', mode: 'chore'),
          _summary('c', mode: 'dice'),
          _summary('d', mode: 'wheel'),
        ],
      );
      String title(String id) =>
          tester.widget<Text>(find.byKey(Key('room-title-$id'))).data!;
      expect(title('a'), startsWith('مهمان‌دار'));
      expect(title('b'), startsWith('کار خانه'));
      expect(title('c'), startsWith('قهوه‌چی'));
      expect(title('d'), startsWith('چرخ شانس'));
      await _unmount(tester);
    });

    testWidgets('an older server answer without the new fields still shows', (
      tester,
    ) async {
      final old = _summary('o', withNewFields: false, mode: null);
      expect(old.options, isEmpty);
      expect(old.name, isNull);
      expect(old.invited, isFalse);
      expect(old.hostName, '');
      await _pump(tester, rooms: [old], token: null);
      expect(find.byKey(const Key('room-o')), findsOneWidget);
      expect(find.byKey(const Key('room-invited-o')), findsNothing);
      await _unmount(tester);
    });
  });

  group('a tap on a tile', () {
    testWidgets('joins the open room of the game and opens no setup page', (
      tester,
    ) async {
      final rig = await _pump(
        tester,
        rooms: [_summary('r5', mode: 'dice'), _summary('r6', mode: 'wheel')],
      );
      await tapKey(tester, const Key('game-chance-dice'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(rig.repo.calls, ['join p1']);
      expect(rig.opened, ['r5']);
      expect(find.byKey(const Key('game-setup')), findsNothing);
      expect(rig.repo.calls, isNot(contains('open')));
      await _unmount(tester);
    });

    testWidgets('does not join a room it is already in', (tester) async {
      final rig = await _pump(
        tester,
        rooms: [
          _summary('r1', game: 'pantomime', mode: null, joined: true),
        ],
      );
      await tapKey(tester, const Key('game-pantomime'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(rig.repo.calls, isEmpty);
      expect(rig.opened, ['r1']);
      expect(find.byKey(const Key('game-setup')), findsNothing);
      await _unmount(tester);
    });

    testWidgets('a mode without a room opens the setup page', (tester) async {
      final rig = await _pump(tester, rooms: [_summary('r5', mode: 'dice')]);
      await _openSetup(tester, const Key('game-chance-wheel'));
      expect(find.byKey(const Key('game-setup')), findsOneWidget);
      expect(rig.opened, isEmpty);
      expect(rig.repo.calls, isEmpty);
      await _unmount(tester);
    });

    testWidgets('the «new room» button opens the setup page on purpose', (
      tester,
    ) async {
      final rig = await _pump(tester, rooms: [_summary('r5', mode: 'dice')]);
      await tapKey(tester, const Key('room-new-r5'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(const Key('game-setup')), findsOneWidget);
      expect(rig.repo.calls, isEmpty);
      await _unmount(tester);
    });

    testWidgets('a long press on the tile opens the setup page', (
      tester,
    ) async {
      final rig = await _pump(tester, rooms: [_summary('r5', mode: 'dice')]);
      final tile = find.byKey(const Key('game-chance-dice'));
      await tester.ensureVisible(tile);
      await tester.pump();
      await tester.longPress(tile);
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(const Key('game-setup')), findsOneWidget);
      expect(rig.opened, isEmpty);
      await _unmount(tester);
    });

    testWidgets('a refused join shows the error and opens nothing', (
      tester,
    ) async {
      final rig = await _pump(tester, rooms: [_summary('r5', mode: 'dice')]);
      rig.repo.joinFailures.add(
        const GamesException(GamesErrors.roomFull, statusCode: 409),
      );
      await tapKey(tester, const Key('game-chance-dice'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(rig.opened, isEmpty);
      expect(find.byType(SnackBar), findsOneWidget);
      await _unmount(tester);
    });

    testWidgets('the age sheet comes once, then the join is made again', (
      tester,
    ) async {
      final rig = await _pump(tester, rooms: [_summary('r5', mode: 'dice')]);
      rig.repo.joinFailures.add(
        const GamesException(
          GamesErrors.adultConfirmationRequired,
          statusCode: 403,
        ),
      );
      await tapKey(tester, const Key('room-join-r5'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(const Key('adult-sheet')), findsOneWidget);
      // A dismissed sheet joins nothing and opens nothing.
      await tapKey(tester, const Key('adult-sheet-cancel'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(rig.repo.calls, ['join p1']);
      expect(rig.opened, isEmpty);
      await _unmount(tester);
    });
  });

  group('the setup page', () {
    Future<void> submit(WidgetTester tester) async {
      await tester.ensureVisible(find.byKey(const Key('open-room-submit')));
      await tester.tap(find.byKey(const Key('open-room-submit')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump(const Duration(milliseconds: 400));
    }

    testWidgets('a name with the default as hint, and the members to invite', (
      tester,
    ) async {
      final rig = await _pump(tester);
      await _openSetup(tester, const Key('game-chance-dice'));
      // Active members only: not me, no dependent, no deleted member.
      for (final id in ['p2', 'p5']) {
        expect(find.byKey(Key('invite-$id')), findsOneWidget, reason: id);
      }
      for (final id in ['p1', 'p3', 'p4']) {
        expect(find.byKey(Key('invite-$id')), findsNothing, reason: id);
      }
      await tapKey(tester, const Key('invite-p5'));
      expect(
        tester.widget<CheckboxListTile>(find.byKey(const Key('invite-p5'))).value,
        isTrue,
      );

      final field = find.byKey(const Key('setup-name-field'));
      await tester.ensureVisible(field);
      expect(
        tester.widget<TextField>(field).decoration!.hintText,
        'قهوه‌چی • علی',
      );
      // At most 40 characters.
      await tester.enterText(field, 'ا' * 50);
      expect(tester.widget<TextField>(field).controller!.text, hasLength(40));
      await tester.enterText(field, 'شام جمعه');
      await submit(tester);
      expect(rig.repo.lastOpenName, 'شام جمعه');
      expect(rig.repo.lastOpenInvites, ['p5']);
      expect(rig.opened, isNotEmpty);
      await _unmount(tester);
    });

    testWidgets('without a name or invitations the call carries neither', (
      tester,
    ) async {
      final rig = await _pump(tester);
      await _openSetup(tester, const Key('game-pantomime'));
      await submit(tester);
      expect(rig.repo.lastOpenName, isNull);
      expect(rig.repo.lastOpenInvites, isEmpty);
      await _unmount(tester);
    });
  });

  group('the live list', () {
    testWidgets('a long poll with the token keeps the list fresh', (
      tester,
    ) async {
      final rig = await _pump(tester, rooms: [_summary('r1', mode: 'dice')]);
      // The first read, then one waiting request with its token.
      expect(rig.repo.roomPolls, hasLength(2));
      expect(rig.repo.roomPolls[0].afterToken, isNull);
      expect(rig.repo.roomPolls[1].afterToken, 't0');
      expect(rig.repo.roomPolls[1].wait, 20);
      expect(find.byKey(const Key('room-r2')), findsNothing);

      rig.repo.roomPolls[1].answer([
        _summary('r2', mode: 'wheel', invited: true),
        _summary('r1', mode: 'dice'),
      ], 't1');
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('room-r2')), findsOneWidget);
      expect(rig.repo.roomPolls, hasLength(3));
      expect(rig.repo.roomPolls[2].afterToken, 't1');
      await _unmount(tester);
    });

    testWidgets('it is paused while a room is on top of the games home', (
      tester,
    ) async {
      final rig = await _pump(
        tester,
        rooms: [_summary('r1', mode: 'dice', joined: true)],
        onOpen: (context, id) => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => Scaffold(
              key: Key('room-page-$id'),
              body: const Text('room'),
            ),
          ),
        ),
      );
      bool waiting() =>
          rig.repo.roomPolls.any((p) => !p.answered && !p.cancelled);
      expect(waiting(), isTrue);
      final before = rig.repo.roomPolls.length;

      await tapKey(tester, const Key('room-r1'));
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byKey(const Key('room-page-r1')), findsOneWidget);
      // No request of the list waits any more: the room needs the slot.
      expect(waiting(), isFalse);
      expect(rig.repo.roomPolls, hasLength(before));

      // Back on the games home: a fresh read, then a waiting request again.
      tester.state<NavigatorState>(find.byType(Navigator)).pop();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump();
      expect(rig.repo.roomPolls.length, greaterThan(before));
      expect(waiting(), isTrue);
      expect(
        rig.repo.roomPolls.skip(before).first.afterToken,
        isNull,
      );
      await _unmount(tester);
    });

    testWidgets('it stops when the app is paused and goes on when it is back', (
      tester,
    ) async {
      final rig = await _pump(tester, rooms: [_summary('r1', mode: 'dice')]);
      bool waiting() =>
          rig.repo.roomPolls.any((p) => !p.answered && !p.cancelled);
      expect(waiting(), isTrue);

      for (final s in [
        AppLifecycleState.inactive,
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(s);
      }
      await tester.pump();
      expect(waiting(), isFalse);

      for (final s in [
        AppLifecycleState.hidden,
        AppLifecycleState.inactive,
        AppLifecycleState.resumed,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(s);
      }
      await tester.pump();
      await tester.pump();
      expect(waiting(), isTrue);
      await _unmount(tester);
    });

    testWidgets('a server without tokens: the list is read every 15 s', (
      tester,
    ) async {
      final rig = await _pump(
        tester,
        rooms: [_summary('r1', mode: 'dice')],
        token: null,
      );
      // No request is held; only plain reads.
      final first = rig.repo.roomPolls.length;
      expect(rig.repo.roomPolls.every((p) => p.afterToken == null), isTrue);
      await tester.pump(const Duration(seconds: 10));
      expect(rig.repo.roomPolls, hasLength(first));
      await tester.pump(const Duration(seconds: 6));
      await tester.pump();
      expect(rig.repo.roomPolls.length, greaterThan(first));
      expect(rig.repo.roomPolls.every((p) => p.afterToken == null), isTrue);
      await _unmount(tester);
    });
  });
}
