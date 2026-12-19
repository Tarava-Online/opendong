import 'package:dongino/api/group_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/games/end_screen.dart';
import 'package:dongino/features/games/game_setup_screen.dart';
import 'package:dongino/features/games/games_home_screen.dart';
import 'package:dongino/features/games/truth_dare_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';
import '../helpers/fakes.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

Map<String, Object?> _game(
  String game, {
  List<String> levels = const ['family', 'friends'],
  List<String>? locked,
  Map<String, Object?>? rules,
}) => {
  'game': game,
  'levels': levels,
  'locked_levels': ?locked,
  'level_rules': ?rules,
  'min_players': 2,
  'max_players': 20,
};

const _ruleLines = ['قانون یک', 'قانون دو', 'قانون سه'];

Future<FakeGamesRepository> _pumpHome(
  WidgetTester tester,
  List<Map<String, Object?>> games,
) async {
  final repo = FakeGamesRepository()
    ..homeAnswer = GamesHome.fromJson({'can_open': true, 'games': games});
  final List<Override> overrides = [
    authControllerProvider.overrideWith(SignedInAuthController.new),
    currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
    gamesRepositoryProvider.overrideWithValue(repo),
    billingClientProvider.overrideWithValue(FakeBillingClient()),
    giftCodesOfferedProvider.overrideWithValue(false),
  ];
  await pumpGame(
    tester,
    GamesHomeScreen(onOpenRoom: (_) {}),
    overrides: overrides,
  );
  await tester.pump();
  await tester.pump();
  await tester.pump();
  return repo;
}

Room _td(Map<String, Object?> view, {Map<String, Object?>? options}) =>
    parseRoom(
      roomJson(
        game: 'truth_dare',
        options: options ?? const {},
        players: [
          playerJson('p1', name: 'سارا', score: 14),
          playerJson('p2', name: 'مینا', score: 11),
          playerJson('p3', name: 'علی', score: 9),
        ],
        view: view,
      ),
    );

Map<String, Object?> _tdView(
  String phase, {
  Map<String, Object?>? progress,
  Map<String, Object?> extra = const {},
}) => {
  'phase': phase,
  'player_id': 'p1',
  'card': {'id': 'c1', 'kind': 'dare', 'text': 'یک شعر بخوان'},
  'cards_left': 42,
  'passes_left': 1,
  'vote': {'yes': 0, 'no': 0, 'voters': 2, 'mine': <String, Object?>{}},
  'progress': ?progress,
  ...extra,
};

void main() {
  group('the games grid', () {
    testWidgets('has a tile with a label for every game and mode', (
      tester,
    ) async {
      await _pumpHome(tester, [
        _game('truth_dare'),
        _game('pantomime'),
        _game('esm_famil', levels: const ['family']),
        _game('chance'),
      ]);
      for (final label in [
        'فال حافظ',
        'فال ایرج میرزا',
        'جرئت حقیقت',
        'پانتومیم',
        'اسم و فامیل',
        'قهوه‌چی',
        'چرخ شانس',
        'مهمان‌دار',
        'کار خانه',
      ]) {
        expect(find.bySemanticsLabel(label), findsOneWidget, reason: label);
      }
      // A picture, no visible text on a tile.
      expect(find.text('پانتومیم'), findsNothing);
    });

    testWidgets('the badge shows for the games that list adult as locked', (
      tester,
    ) async {
      await _pumpHome(tester, [
        _game('truth_dare', locked: const ['adult']),
        _game('pantomime', locked: const []),
        _game('esm_famil', levels: const ['family'], locked: const []),
      ]);
      expect(find.byKey(const Key('adult-badge')), findsOneWidget);
      await tester.tap(find.byKey(const Key('adult-badge')));
      await tester.pump();
      expect(find.text('به‌زودی'), findsOneWidget);
    });

    testWidgets('an old server without locked_levels: truth or dare and '
        'pantomime show the badge', (tester) async {
      await _pumpHome(tester, [
        _game('truth_dare'),
        _game('pantomime'),
        _game('esm_famil', levels: const ['family']),
      ]);
      expect(find.byKey(const Key('adult-badge')), findsNWidgets(2));
    });
  });

  group('the setup page', () {
    GameInfo info() => GameInfo.fromJson(
      _game(
        'truth_dare',
        levels: const ['family', 'friends', 'ruthless'],
        locked: const ['adult'],
        rules: {'ruthless': _ruleLines},
      ),
    );

    testWidgets('has the level and the truth or dare options on one page', (
      tester,
    ) async {
      await pumpGame(
        tester,
        GameSetupScreen(info: info(), groupId: 'g1'),
      );
      for (final key in [
        'opt-level-family',
        'opt-level-friends',
        'opt-level-ruthless',
        'opt-level-adult',
        'opt-rounds-inc',
        'opt-turn-seconds-30',
        'opt-turn-seconds-60',
        'opt-turn-seconds-90',
        'opt-turn-seconds-0',
        'opt-passes-inc',
        'opt-truth-points-inc',
        'opt-dare-points-inc',
        'open-room-submit',
      ]) {
        final finder = find.byKey(Key(key));
        await tester.ensureVisible(finder);
        expect(finder, findsOneWidget, reason: key);
      }
      expect(find.byKey(const Key('setup-rules')), findsNothing);
      expect(find.text('شروع بازی'), findsOneWidget);
      expect(
        textOf(tester, const Key('setup-summary')),
        contains('بازیکن'),
      );
    });

    testWidgets('ruthless shows its rules from the server', (tester) async {
      await pumpGame(
        tester,
        GameSetupScreen(info: info(), groupId: 'g1'),
      );
      await tapKey(tester, const Key('opt-level-ruthless'));
      expect(find.byKey(const Key('setup-rules')), findsOneWidget);
      for (final line in _ruleLines) {
        expect(find.textContaining(line), findsOneWidget);
      }
      await tapKey(tester, const Key('opt-level-family'));
      expect(find.byKey(const Key('setup-rules')), findsNothing);
    });

    testWidgets('a locked level cannot be picked', (tester) async {
      await pumpGame(
        tester,
        GameSetupScreen(info: info(), groupId: 'g1'),
      );
      await tapKey(tester, const Key('opt-level-adult'));
      expect(find.byKey(const Key('setup-rules')), findsNothing);
      expect(find.text('به‌زودی'), findsOneWidget);
    });
  });

  group('the header', () {
    testWidgets('shows round, turns and the countdown of progress', (
      tester,
    ) async {
      final rig = GameRig();
      await pumpGame(
        tester,
        TruthDareScreen(
          room: _td(
            _tdView(
              'card',
              progress: {
                'round': 4,
                'rounds': 10,
                'turns_done': 3,
                'turns_left': 60,
                'deadline': fixtureNow + 42000,
              },
            ),
          ),
          controller: rig.controller,
        ),
      );
      expect(textOf(tester, const Key('header-round')), 'دور ۴ از ۱۰');
      expect(
        textOf(tester, const Key('header-turns')),
        '۳ گذشته · ۶۰ مانده',
      );
      expect(find.byKey(const Key('countdown-ring')), findsOneWidget);
      expect(find.byKey(const Key('segment-3-done')), findsOneWidget);
      expect(find.byKey(const Key('segment-4-now')), findsOneWidget);
      expect(find.byKey(const Key('segment-5-left')), findsOneWidget);
      expect(textOf(tester, const Key('header-turn')), 'نوبت سارا');
    });

    testWidgets('hides what progress does not tell', (tester) async {
      final rig = GameRig();
      await pumpGame(
        tester,
        TruthDareScreen(
          room: _td(_tdView('card', progress: {'round': 2})),
          controller: rig.controller,
        ),
      );
      expect(textOf(tester, const Key('header-round')), 'دور ۲');
      expect(find.byKey(const Key('header-turns')), findsNothing);
      expect(find.byKey(const Key('countdown-ring')), findsNothing);
      expect(find.byKey(const Key('segment-bar')), findsNothing);
    });

    testWidgets('an old server without progress still works', (tester) async {
      final rig = GameRig();
      await pumpGame(
        tester,
        TruthDareScreen(room: _td(_tdView('card')), controller: rig.controller),
      );
      expect(find.byKey(const Key('header-round')), findsNothing);
      expect(find.byKey(const Key('td-card')), findsOneWidget);
    });
  });

  group('the results', () {
    Map<String, Object?> finished({bool results = true}) => _tdView(
      'finished',
      extra: {
        if (results) ...{
          'results': [
            {
              'player_id': 'p1',
              'score': 14,
              'rank': 1,
              'stats': {'truths': 4, 'dares': 5, 'passes': 1, 'not_done': 0},
              'parts': [
                {'key': 'truths', 'count': 4, 'points': 4},
                {'key': 'dares', 'count': 5, 'points': 10},
                {'key': 'passes', 'count': 1, 'points': 0},
                {'key': 'not_done', 'count': 0, 'points': 0},
                {'key': 'mystery', 'count': 7, 'points': 7},
              ],
            },
            {
              'player_id': 'p2',
              'score': 11,
              'rank': 2,
              'stats': {'truths': 3, 'not_done': 2, 'future_stat': 9},
              'parts': <Object?>[],
            },
            {
              'player_id': 'p3',
              'score': 9,
              'rank': 3,
              'stats': {'passes': 2},
              'parts': <Object?>[],
            },
          ],
          'awards': [
            {'key': 'bravest', 'player_id': 'p1', 'value': 5},
            {'key': 'most_honest', 'player_id': 'p2', 'value': 3},
            {'key': 'something_new', 'player_id': 'p3', 'value': 1},
          ],
        },
      },
    );

    Future<void> pumpEnd(WidgetTester tester, Room room) async {
      final rig = GameRig();
      await pumpGame(
        tester,
        EndView(room: room, controller: rig.controller, onBack: () {}),
      );
    }

    testWidgets('shows a podium, the breakdown and the awards', (
      tester,
    ) async {
      await pumpEnd(tester, _td(finished()));
      expect(find.byKey(const Key('podium-1')), findsOneWidget);
      expect(find.byKey(const Key('podium-2')), findsOneWidget);
      expect(find.byKey(const Key('podium-3')), findsOneWidget);
      // The stacked bars and their legend.
      expect(find.byKey(const Key('end-stacked-bar')), findsOneWidget);
      expect(find.byKey(const Key('end-bar-p1')), findsOneWidget);
      expect(find.text('حقیقت گفت'), findsOneWidget);
      expect(find.text('جرئت انجام داد'), findsOneWidget);
      // An unknown key shows nothing and does not crash.
      expect(find.textContaining('mystery'), findsNothing);
      expect(find.text('شجاع‌ترین: سارا'), findsOneWidget);
      expect(find.text('راستگوترین: مینا'), findsOneWidget);
      expect(find.byKey(const Key('award-something_new')), findsNothing);
      expect(find.byKey(const Key('end-share')), findsOneWidget);
      expect(find.byKey(const Key('end-again')), findsOneWidget);
      expect(find.text('یک دست دیگر'), findsOneWidget);
      expect(find.text('اشتراک به‌صورت عکس'), findsOneWidget);
      expect(find.text('برگشت به بازی‌ها'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a bar opens its lines on tap', (tester) async {
      await pumpEnd(tester, _td(finished()));
      expect(find.byKey(const Key('end-breakdown-p1')), findsNothing);
      await tester.ensureVisible(find.byKey(const Key('end-toggle-p1')));
      await tapKey(tester, const Key('end-toggle-p1'));
      expect(find.byKey(const Key('end-breakdown-p1')), findsOneWidget);
      expect(find.text('حقیقت گفت: ۴ × ۱ = ۴'), findsOneWidget);
      expect(find.text('جرئت انجام داد: ۵ × ۲ = ۱۰'), findsOneWidget);
      expect(find.text('رد کرد: ۱'), findsOneWidget);
    });

    testWidgets('an old server without results shows the score list', (
      tester,
    ) async {
      await pumpEnd(tester, _td(finished(results: false)));
      for (final id in ['p1', 'p2', 'p3']) {
        expect(find.byKey(Key('end-score-$id')), findsOneWidget);
      }
      expect(find.byKey(const Key('end-stacked-bar')), findsNothing);
      expect(find.byKey(const Key('end-awards')), findsNothing);
    });
  });

  test('every view parses progress, results and awards as optional', () {
    for (final game in ['pantomime', 'truth_dare', 'esm_famil', 'chance']) {
      final bare = GameView.parse(game, {'phase': 'x'})!;
      expect(bare.progress, isNull);
      expect(bare.results, isNull);
      expect(bare.awards, isEmpty);
      final full = GameView.parse(game, {
        'phase': 'x',
        'progress': {
          'round': 1,
          'rounds': null,
          'turns_done': 0,
          'turns_left': null,
          'deadline': 5,
        },
        'results': [
          {'player_id': 'a', 'score': 1, 'rank': 1},
        ],
        'awards': [
          {'key': 'k', 'player_id': 'a', 'value': 1},
          'junk',
        ],
      })!;
      expect(full.progress!.round, 1);
      expect(full.progress!.rounds, isNull);
      expect(full.progress!.deadline, 5);
      expect(full.results!.single.playerId, 'a');
      expect(full.awards.single.key, 'k');
    }
  });
}
