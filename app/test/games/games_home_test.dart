import 'package:dongino/api/group_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/billing/gift_api.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/games/games_home_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/l10n/gen/app_localizations_fa.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';
import '../helpers/fakes.dart';
import '../helpers/gifts.dart';
import '../helpers/groups.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

final _fa = AppLocalizationsFa();

GamesHome _home({bool canOpen = true, bool unknown = false}) =>
    GamesHome.fromJson({
      'can_open': canOpen,
      'games': [
        {
          'game': 'pantomime',
          'levels': ['family', 'friends', 'adult'],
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
        if (unknown)
          {
            'game': 'quiz',
            'levels': ['family'],
            'min_players': 2,
            'max_players': 8,
          },
      ],
    });

RoomSummary _summary(
  String id, {
  String game = 'pantomime',
  bool joined = false,
}) => RoomSummary.fromJson({
  'id': id,
  'game': game,
  'level': 'family',
  'status': 'lobby',
  'host_id': 'p1',
  'player_count': 3,
  'joined': joined,
});

class _Opened {
  final rooms = <String>[];
  int purchases = 0;
  int gifts = 0;
}

Future<(FakeGamesRepository, _Opened)> _pump(
  WidgetTester tester, {
  GamesHome? home,
  List<RoomSummary> rooms = const [],
  bool billing = false,
  bool gift = false,
}) async {
  final repo = FakeGamesRepository()
    ..homeAnswer = home ?? _home()
    ..roomList = rooms;
  final opened = _Opened();
  final client = FakeBillingClient()..supported = billing;
  final List<Override> overrides = [
    authControllerProvider.overrideWith(SignedInAuthController.new),
    currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
    gamesRepositoryProvider.overrideWithValue(repo),
    // A room the account is not in is joined with the people of this phone.
    myGamePeopleProvider('g1').overrideWith(
      (ref) async => [
        Person.fromJson(personJson('p1', name: 'علی', isMe: true)),
      ],
    ),
    billingClientProvider.overrideWithValue(client),
    giftCodesOfferedProvider.overrideWithValue(gift),
    giftApiProvider.overrideWithValue(
      GiftApi(
        fakeDio(
          FakeAdapter(
            (r) => jsonBody(200, giftStateJson(canRedeem: gift)),
          ),
        ),
      ),
    ),
  ];
  await pumpGame(
    tester,
    GamesHomeScreen(
      onOpenRoom: opened.rooms.add,
      onOpenPurchase: () => opened.purchases++,
      onOpenGift: () => opened.gifts++,
    ),
    overrides: overrides,
  );
  // The home and the rooms come from (fake) requests.
  await tester.pump();
  await tester.pump();
  await tester.pump();
  return (repo, opened);
}

void main() {
  testWidgets('it lists the games and the open rooms', (tester) async {
    await _pump(
      tester,
      rooms: [_summary('r1', joined: true), _summary('r2', game: 'chance')],
    );
    for (final tile in [
      'fal',
      'truth_dare',
      'pantomime',
      'esm_famil',
      'chance-dice',
      'chance-wheel',
      'chance-qahvechi',
      'chance-chore',
    ]) {
      expect(find.byKey(Key('game-$tile')), findsOneWidget);
    }
    expect(find.byKey(const Key('room-r1')), findsOneWidget);
    expect(find.byKey(const Key('room-r2')), findsOneWidget);
    expect(find.byKey(const Key('games-locked')), findsNothing);
    expect(find.byKey(const Key('games-no-rooms')), findsNothing);
  });

  testWidgets('every chance mode is a game of its own, never «قرعه‌کشی»', (
    tester,
  ) async {
    await _pump(
      tester,
      rooms: [
        RoomSummary.fromJson({
          'id': 'r5',
          'game': 'chance',
          'mode': 'wheel',
          'level': 'family',
          'status': 'lobby',
          'host_id': 'p1',
          'player_count': 3,
          'joined': false,
        }),
        RoomSummary.fromJson({
          'id': 'r6',
          'game': 'chance',
          'options': {'mode': 'chore'},
          'level': 'family',
          'status': 'lobby',
          'host_id': 'p1',
          'player_count': 3,
          'joined': false,
        }),
      ],
    );
    for (final label in ['قهوه‌چی', 'چرخ شانس', 'مهمان‌دار', 'کار خانه']) {
      expect(find.bySemanticsLabel(label), findsOneWidget, reason: label);
    }
    // The running rooms carry the name of their mode.
    for (final (id, name) in [('r5', 'چرخ شانس'), ('r6', 'کار خانه')]) {
      expect(
        find.descendant(
          of: find.byKey(Key('room-$id')),
          matching: find.text(name),
        ),
        findsOneWidget,
        reason: id,
      );
    }
    expect(find.textContaining('قرعه‌کشی'), findsNothing);
    expect(find.bySemanticsLabel('قرعه‌کشی'), findsNothing);
  });

  testWidgets('the setup of a chance mode has no mode picker', (tester) async {
    await _pump(tester);
    await tapKey(tester, const Key('game-chance-wheel'));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byKey(const Key('setup-hero-tile')), findsOneWidget);
    expect(
      tester.widget<Text>(find.byKey(const Key('setup-title'))).data,
      'چرخ شانس',
    );
    expect(
      tester.widget<Text>(find.byKey(const Key('setup-rule'))).data,
      _fa.gamesModeWheelHint,
    );
    for (final mode in ['chore', 'qahvechi', 'dice', 'wheel']) {
      expect(find.byKey(Key('opt-mode-$mode')), findsNothing);
    }
    expect(find.text('حالت'), findsNothing);
    expect(find.textContaining('قرعه‌کشی'), findsNothing);
  });

  testWidgets('no open rooms says so', (tester) async {
    await _pump(tester);
    expect(find.byKey(const Key('games-no-rooms')), findsOneWidget);
  });

  testWidgets('a room opens from the list', (tester) async {
    final (repo, opened) = await _pump(tester, rooms: [_summary('r2')]);
    await tapKey(tester, const Key('room-r2'));
    await settleRequests(tester);
    // A room the account is not in is joined first, then it opens.
    expect(repo.calls, ['join p1']);
    expect(opened.rooms, ['r2']);
  });

  testWidgets('a room of an unknown game asks for an update', (tester) async {
    final (_, opened) = await _pump(
      tester,
      rooms: [_summary('r9', game: 'quiz')],
    );
    await tapKey(tester, const Key('room-r9'));
    expect(opened.rooms, isEmpty);
    expect(find.text(_fa.gamesUpdateApp), findsWidgets);
  });

  testWidgets('an unknown game in the list cannot be opened', (tester) async {
    final (repo, _) = await _pump(tester, home: _home(unknown: true));
    final card = find.byKey(const Key('game-quiz'));
    expect(card, findsOneWidget);
    await tester.ensureVisible(card);
    await tester.tap(card);
    await tester.pump();
    expect(find.byKey(const Key('open-room-submit')), findsNothing);
    expect(repo.calls, isEmpty);
  });

  testWidgets('opening a pantomime room sends the chosen level and options', (
    tester,
  ) async {
    final (repo, opened) = await _pump(tester);
    await tapKey(tester, const Key('game-pantomime'));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byKey(const Key('open-room-submit')), findsOneWidget);
    // The level `adult` is shown locked and cannot be picked.
    await tapKey(tester, const Key('opt-level-adult'));
    expect(find.text(_fa.gamesTileSoon), findsWidgets);
    await tapKey(tester, const Key('opt-level-friends'));
    await tapKey(tester, const Key('opt-rounds-3'));
    await tapKey(tester, const Key('opt-seconds-90'));
    await tapKey(tester, const Key('opt-balance-keep'));
    await tapKey(tester, const Key('open-room-submit'));
    await tester.pump(const Duration(milliseconds: 300));
    expect(repo.lastOpen, {
      'game': 'pantomime',
      'level': 'friends',
      'options': {'rounds': 3, 'seconds': 90, 'balance': 'keep'},
    });
    expect(opened.rooms, ['r1']);
  });

  testWidgets('the other games send their own options', (tester) async {
    final (repo, _) = await _pump(tester);
    Future<void> submit() async {
      await tester.ensureVisible(find.byKey(const Key('open-room-submit')));
      await tester.tap(find.byKey(const Key('open-room-submit')));
      await tester.pump();
      // The request answers, then the page leaves.
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump(const Duration(milliseconds: 500));
    }

    await tapKey(tester, const Key('game-truth_dare'));
    await tester.pump(const Duration(milliseconds: 300));
    await tapKey(tester, const Key('opt-rounds-inc'));
    await tapKey(tester, const Key('opt-turn-seconds-90'));
    await tapKey(tester, const Key('opt-passes-dec'));
    await tapKey(tester, const Key('opt-dare-points-inc'));
    await submit();
    expect(repo.lastOpen!['options'], {
      'rounds': 4,
      'turn_seconds': 90,
      'passes': 1,
      'truth_points': 1,
      'dare_points': 3,
    });
    expect(repo.lastOpen!['level'], 'family');

    // A chance tile opens its own mode.
    await tapKey(tester, const Key('game-chance-dice'));
    await tester.pump(const Duration(milliseconds: 300));
    await submit();
    expect(repo.lastOpen!['options'], {'mode': 'dice'});

    await tapKey(tester, const Key('game-esm_famil'));
    await tester.pump(const Duration(milliseconds: 300));
    await submit();
    expect(repo.lastOpen!['options'], {
      'rounds': 3,
      'seconds': 120,
      'columns': [
        'name',
        'family',
        'city',
        'food',
        'animal',
        'fruit',
        'color',
        'thing',
      ],
    });
  });

  testWidgets('esm-famil keeps between 3 and 10 columns', (tester) async {
    final (repo, _) = await _pump(tester);
    await tapKey(tester, const Key('game-esm_famil'));
    await tester.pump(const Duration(milliseconds: 300));
    // Eight are on: remove five, the sixth removal is refused.
    for (final c in ['thing', 'color', 'fruit', 'animal', 'food', 'city']) {
      final chip = find.byKey(Key('opt-column-$c'));
      await tester.ensureVisible(chip);
      await tester.tap(chip);
      await tester.pump();
    }
    await tester.ensureVisible(find.byKey(const Key('open-room-submit')));
    await tester.tap(find.byKey(const Key('open-room-submit')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect((repo.lastOpen!['options']! as Map)['columns'], [
      'name',
      'family',
      'city',
    ]);
  });

  testWidgets('the setup opens the lobby and never starts the game', (
    tester,
  ) async {
    final (repo, opened) = await _pump(tester);
    // A lobby with enough players: the old flow started the game here.
    repo.answer = parseRoom(roomJson(game: 'chance', status: 'lobby'));
    await tapKey(tester, const Key('game-chance-dice'));
    await tester.pump(const Duration(milliseconds: 300));
    await tester.ensureVisible(find.byKey(const Key('open-room-submit')));
    await tester.tap(find.byKey(const Key('open-room-submit')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(repo.calls, contains('open'));
    expect(repo.calls, isNot(contains('start')));
    expect(opened.rooms, isNotEmpty);
  });

  testWidgets('a refusal of the server is shown and nothing opens', (
    tester,
  ) async {
    final (repo, opened) = await _pump(tester);
    repo.openFailure = const GamesException(
      GamesErrors.tooManyRooms,
      statusCode: 409,
    );
    await tapKey(tester, const Key('game-chance-chore'));
    await tester.pump(const Duration(milliseconds: 300));
    await tester.ensureVisible(find.byKey(const Key('open-room-submit')));
    await tester.tap(find.byKey(const Key('open-room-submit')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(opened.rooms, isEmpty);
    expect(find.text(_fa.gamesErrorTooMany), findsOneWidget);
  });

  group('locked', () {
    testWidgets('shows the locked card, joining stays possible', (
      tester,
    ) async {
      final (_, opened) = await _pump(
        tester,
        home: _home(canOpen: false),
        rooms: [_summary('r2')],
      );
      expect(find.byKey(const Key('games-locked')), findsOneWidget);
      // No store and no gift: no button to lead anywhere.
      expect(find.byKey(const Key('games-unlock')), findsNothing);
      expect(find.byKey(const Key('games-gift')), findsNothing);
      await tapKey(tester, const Key('room-r2'));
      await settleRequests(tester);
      expect(opened.rooms, ['r2']);
    });

    testWidgets('opening a room is refused with the locked text', (
      tester,
    ) async {
      final (repo, _) = await _pump(tester, home: _home(canOpen: false));
      await tapKey(tester, const Key('game-chance-dice'));
      expect(find.byKey(const Key('open-room-submit')), findsNothing);
      expect(repo.calls, isEmpty);
      expect(find.text(_fa.gamesLockedTitle), findsWidgets);
    });

    testWidgets('leads to the purchase screen and the gift screen', (
      tester,
    ) async {
      final (_, opened) = await _pump(
        tester,
        home: _home(canOpen: false),
        billing: true,
        gift: true,
      );
      await tapKey(tester, const Key('games-unlock'));
      expect(opened.purchases, 1);
      await tapKey(tester, const Key('games-gift'));
      expect(opened.gifts, 1);
    });

    testWidgets('the locked card is gone when the room can be opened', (
      tester,
    ) async {
      await _pump(tester, billing: true, gift: true);
      expect(find.byKey(const Key('games-locked')), findsNothing);
    });
  });

  testWidgets('another feature can add a card to the list', (tester) async {
    gamesHomeExtraCards.add(
      (context) => const Text('extra-card', key: Key('extra-card')),
    );
    addTearDown(gamesHomeExtraCards.clear);
    await _pump(tester);
    expect(find.byKey(const Key('extra-card')), findsOneWidget);
  });

  testWidgets('a failed load shows a retry', (tester) async {
    await pumpGame(
      tester,
      GamesHomeScreen(onOpenRoom: (_) {}),
      overrides: [
        authControllerProvider.overrideWith(SignedInAuthController.new),
        currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
        gamesRepositoryProvider.overrideWithValue(_Failing()),
        billingClientProvider.overrideWithValue(FakeBillingClient()),
        giftCodesOfferedProvider.overrideWithValue(false),
      ],
    );
    await tester.pump();
    await tester.pump();
    expect(find.byKey(const Key('games-load-failed')), findsOneWidget);
  });

  testWidgets('at scale 1.3 on a small phone nothing overflows', (
    tester,
  ) async {
    await _pump(tester, home: _home(unknown: true), rooms: [_summary('r1')]);
    expect(tester.takeException(), isNull);
  });
}

/// A repository whose `home` fails.
class _Failing extends FakeGamesRepository {
  @override
  Future<GamesHome> home(String groupId) =>
      Future<GamesHome>.error(const GamesException(GamesErrors.network));
}
