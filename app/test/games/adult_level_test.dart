import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/games/game_setup_screen.dart';
import 'package:dongino/features/games/games_home_screen.dart';
import 'package:dongino/features/games/lobby_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/adult.dart';
import '../helpers/billing.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

const _required = GamesException(
  GamesErrors.adultConfirmationRequired,
  statusCode: 403,
);
const _notAllowed = GamesException(
  GamesErrors.levelNotAllowed,
  statusCode: 403,
);

const _sheet = Key('adult-sheet');

Future<void> _tickAndConfirm(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('adult-sheet-check')));
  await tester.pump();
  await tester.tap(find.byKey(const Key('adult-sheet-confirm')));
  // The sheet closes, the call after it runs.
  for (var i = 0; i < 6; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

List<Override> _auth(AdultAuthSpy spy) => [
  authControllerProvider.overrideWith(() => spy),
];

GameInfo _truthDare({bool adultOpen = true}) => GameInfo.fromJson({
  'game': 'truth_dare',
  'levels': ['family', 'friends', if (adultOpen) 'adult'],
  'locked_levels': <String>[],
  'min_players': 2,
  'max_players': 20,
});

/// Opens the setup page the way the games tab does and keeps what it pops.
class _SetupHost extends StatefulWidget {
  const _SetupHost({required this.adultConfirmed});

  final bool adultConfirmed;

  @override
  State<_SetupHost> createState() => _SetupHostState();
}

class _SetupHostState extends State<_SetupHost> {
  OpenRoomRequest? result;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        TextButton(
          key: const Key('host-go'),
          onPressed: () async {
            final r = await Navigator.of(context).push<OpenRoomRequest>(
              MaterialPageRoute(
                builder: (_) => GameSetupScreen(
                  info: _truthDare(),
                  groupId: 'g1',
                  adultConfirmed: widget.adultConfirmed,
                ),
              ),
            );
            setState(() => result = r);
          },
          child: const Text('go'),
        ),
        Text(result?.level ?? 'none', key: const Key('host-level')),
      ],
    );
  }
}

Future<String> _pickAndSubmit(WidgetTester tester, String levelKey) async {
  await tapKey(tester, const Key('host-go'));
  await tester.pump(const Duration(milliseconds: 400));
  await tapKey(tester, Key(levelKey));
  // A sheet, if one opens, slides up.
  await tester.pump(const Duration(milliseconds: 500));
  return '';
}

Room _adultLobby({List<String> mine = const ['p1']}) => parseRoom(
  roomJson(
    level: 'adult',
    status: 'lobby',
    mine: mine,
    hostId: 'p1',
    players: [
      playerJson('p1', name: 'علی', team: 0),
      playerJson('p2', name: 'رضا', team: 1),
    ],
  ),
);

List<Override> get _peopleOverrides => [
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

Future<GameRig> _pumpLobby(
  WidgetTester tester,
  Room room,
  AdultAuthSpy spy,
) async {
  final rig = GameRig();
  await pumpGame(
    tester,
    LobbyView(room: room, controller: rig.controller, groupId: 'g1'),
    overrides: [..._peopleOverrides, ..._auth(spy)],
  );
  await tester.pump();
  await tester.pump();
  return rig;
}

String _snack(WidgetTester tester) => tester
    .widget<Text>(
      find.descendant(
        of: find.byType(SnackBar),
        matching: find.byType(Text),
      ),
    )
    .data!;

void main() {
  group('the adult level in the setup page', () {
    testWidgets('picking it asks first; confirming picks it', (tester) async {
      final spy = AdultAuthSpy();
      await pumpGame(
        tester,
        const _SetupHost(adultConfirmed: false),
        overrides: _auth(spy),
      );
      await _pickAndSubmit(tester, 'opt-level-adult');
      expect(find.byKey(_sheet), findsOneWidget);
      expect(spy.confirms, 0);
      await _tickAndConfirm(tester);
      expect(spy.confirms, 1);
      expect(find.byKey(_sheet), findsNothing);
      await tapKey(tester, const Key('open-room-submit'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(textOf(tester, const Key('host-level')), 'adult');
    });

    testWidgets('a cancelled sheet leaves the level as it was', (tester) async {
      final spy = AdultAuthSpy();
      await pumpGame(
        tester,
        const _SetupHost(adultConfirmed: false),
        overrides: _auth(spy),
      );
      await _pickAndSubmit(tester, 'opt-level-adult');
      await tapKey(tester, const Key('adult-sheet-cancel'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(_sheet), findsNothing);
      await tapKey(tester, const Key('open-room-submit'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(spy.confirms, 0);
      expect(textOf(tester, const Key('host-level')), 'family');
    });

    testWidgets('an account that confirmed is not asked', (tester) async {
      final spy = AdultAuthSpy();
      await pumpGame(
        tester,
        const _SetupHost(adultConfirmed: true),
        overrides: _auth(spy),
      );
      await _pickAndSubmit(tester, 'opt-level-adult');
      expect(find.byKey(_sheet), findsNothing);
      await tapKey(tester, const Key('open-room-submit'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(textOf(tester, const Key('host-level')), 'adult');
    });
  });

  group('opening and starting an adult room', () {
    testWidgets('adult_confirmation_required on open: sheet, one more try', (
      tester,
    ) async {
      final spy = AdultAuthSpy();
      final repo = FakeGamesRepository()
        ..homeAnswer = GamesHome.fromJson({
          'can_open': true,
          'adult_confirmed': true,
          'games': [
            {
              'game': 'truth_dare',
              'levels': ['family', 'friends', 'adult'],
              'locked_levels': <String>[],
              'min_players': 2,
              'max_players': 20,
            },
          ],
        })
        ..openFailure = _required;
      spy.onConfirm = () => repo.openFailure = null;
      final opened = <String>[];
      await pumpGame(
        tester,
        GamesHomeScreen(onOpenRoom: opened.add),
        overrides: [
          ..._auth(spy),
          currentGroupProvider.overrideWithValue(
            Group.fromJson(groupJson()),
          ),
          gamesRepositoryProvider.overrideWithValue(repo),
          billingClientProvider.overrideWithValue(FakeBillingClient()),
          giftCodesOfferedProvider.overrideWithValue(false),
        ],
      );
      for (var i = 0; i < 3; i++) {
        await tester.pump();
      }
      await tapKey(tester, const Key('game-truth_dare'));
      await tester.pump(const Duration(milliseconds: 400));
      await tapKey(tester, const Key('opt-level-adult'));
      await tapKey(tester, const Key('open-room-submit'));
      await tester.pump(const Duration(milliseconds: 400));
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(repo.calls.where((c) => c == 'open'), hasLength(1));
      expect(find.byKey(_sheet), findsOneWidget);

      await _tickAndConfirm(tester);
      expect(repo.calls.where((c) => c == 'open'), hasLength(2));
      expect(opened, ['r1']);
    });

    testWidgets('adult_confirmation_required on start: sheet, one more start', (
      tester,
    ) async {
      final spy = AdultAuthSpy();
      final rig = await _pumpLobby(tester, _adultLobby(), spy);
      rig.repo.startFailures.add(_required);
      await tapKey(tester, const Key('lobby-start'));
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(rig.repo.calls, ['start']);
      expect(find.byKey(_sheet), findsOneWidget);

      await _tickAndConfirm(tester);
      expect(rig.repo.calls, ['start', 'start']);
      expect(spy.confirms, 1);
    });

    testWidgets('start: a cancelled sheet does not start again', (tester) async {
      final spy = AdultAuthSpy();
      final rig = await _pumpLobby(tester, _adultLobby(), spy);
      rig.repo.startFailures.add(_required);
      await tapKey(tester, const Key('lobby-start'));
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      await tapKey(tester, const Key('adult-sheet-cancel'));
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(rig.repo.calls, ['start']);
      expect(spy.confirms, 0);
    });
  });

  group('the lobby of an adult room', () {
    testWidgets('no guest button and no dependents to add', (tester) async {
      await _pumpLobby(tester, _adultLobby(), AdultAuthSpy());
      expect(find.byKey(const Key('lobby-guest')), findsNothing);
      expect(find.byKey(const Key('join-p4')), findsNothing);
    });

    testWidgets('another level keeps both', (tester) async {
      final room = parseRoom(
        roomJson(
          level: 'family',
          status: 'lobby',
          mine: ['p1'],
          hostId: 'p1',
        ),
      );
      await _pumpLobby(tester, room, AdultAuthSpy());
      expect(find.byKey(const Key('lobby-guest')), findsOneWidget);
      expect(find.byKey(const Key('join-p4')), findsOneWidget);
    });

    testWidgets('level_not_allowed says who may play', (tester) async {
      final rig = await _pumpLobby(tester, _adultLobby(), AdultAuthSpy());
      rig.repo.patchFailure = _notAllowed;
      await tapKey(tester, const Key('team-p1-1'));
      await tester.pump();
      expect(
        _snack(tester),
        'در بازی +۱۸ فقط بزرگسالانی بازی می‌کنند که خودشان حساب دارند و '
        'سنشان را تأیید کرده‌اند',
      );
    });
  });
}
