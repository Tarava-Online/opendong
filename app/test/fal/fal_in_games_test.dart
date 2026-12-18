import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/games/games_home_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/theme/app_skin.dart';
import 'package:dongino/theme/yalda_art.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../games/games_fixtures.dart';
import '../helpers/fakes.dart';
import 'fal_helpers.dart';

class _Harness extends FalHarness {
  _Harness(this.repo);

  final FakeGamesRepository repo;

  @override
  List<Override> get overrides => [
    ...super.overrides,
    authControllerProvider.overrideWith(SignedInAuthController.new),
    gamesRepositoryProvider.overrideWithValue(repo),
    giftCodesOfferedProvider.overrideWithValue(false),
  ];
}

FakeGamesRepository _repo() => FakeGamesRepository()
  ..homeAnswer = GamesHome.fromJson({
    'can_open': true,
    'games': [
      {
        'game': 'truth_dare',
        'levels': ['family', 'friends'],
        'locked_levels': ['adult'],
        'min_players': 2,
        'max_players': 20,
      },
    ],
  });

Future<void> _pumpHome(WidgetTester tester, {AppSkin skin = AppSkin.classic}) =>
    pumpFal(
      tester,
      _Harness(_repo()),
      home: const GamesHomeScreen(),
      skin: skin,
      settle: false,
    ).then((_) async {
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 20));
      }
    });

void main() {
  testWidgets('the fal tile is first in the games and opens the fal', (
    tester,
  ) async {
    await _pumpHome(tester);
    final tile = find.bySemanticsLabel('فال حافظ');
    expect(tile, findsOneWidget);
    await tester.tap(tile);
    await tester.pumpAndSettle();
    expect(find.text('fal-opened'), findsOneWidget);
  });

  testWidgets('the Iraj Mirza tile follows the fal tile, closed and +18', (
    tester,
  ) async {
    await _pumpHome(tester);
    final tile = find.bySemanticsLabel('فال ایرج میرزا');
    expect(tile, findsOneWidget);
    final tiles = tester.widgetList<Widget>(
      find.descendant(
        of: find.byKey(const Key('games-grid')),
        matching: find.byWidgetPredicate(
          (w) =>
              w.key == const Key('game-fal') ||
              w.key == const Key('game-fal-iraj'),
        ),
      ),
    );
    expect(tiles.map((w) => w.key), [
      const Key('game-fal'),
      const Key('game-fal-iraj'),
    ]);
    // The picture has the dark sepia filter and the badge is on the tile.
    expect(
      find.descendant(
        of: find.byKey(const Key('game-fal-iraj')),
        matching: find.byType(ColorFiltered),
      ),
      findsOneWidget,
    );
    expect(
      find.descendant(
        of: find.byKey(const Key('game-fal-iraj')),
        matching: find.text('+۱۸'),
      ),
      findsOneWidget,
    );
    await tester.tap(tile);
    await tester.pump();
    expect(
      find.text('فال ایرج میرزا به‌زودی، فقط برای بزرگسالان'),
      findsOneWidget,
    );
    expect(find.text('fal-opened'), findsNothing);
  });

  testWidgets('the badge of the Iraj Mirza tile says the same', (
    tester,
  ) async {
    await _pumpHome(tester);
    await tester.tap(
      find.descendant(
        of: find.byKey(const Key('game-fal-iraj')),
        matching: find.byKey(const Key('fal-iraj-tile-badge')),
      ),
    );
    await tester.pump();
    expect(
      find.text('فال ایرج میرزا به‌زودی، فقط برای بزرگسالان'),
      findsOneWidget,
    );
  });

  testWidgets('the Yalda banner of the games has the fal button', (
    tester,
  ) async {
    await _pumpHome(tester, skin: AppSkin.yalda);
    expect(find.byType(YaldaBanner), findsOneWidget);
    expect(find.text('فال بگیر'), findsOneWidget);
    await tester.tap(find.byKey(const Key('yalda-fal')));
    await tester.pumpAndSettle();
    expect(find.text('fal-opened'), findsOneWidget);
  });

  testWidgets('the classic skin has no banner and no button', (tester) async {
    await _pumpHome(tester);
    expect(find.byKey(const Key('yalda-fal')), findsNothing);
  });

  testWidgets('a Yalda banner without a callback has no button', (
    tester,
  ) async {
    await pumpFal(
      tester,
      FalHarness(),
      home: const Scaffold(body: YaldaBanner()),
      skin: AppSkin.yalda,
    );
    expect(find.byKey(const Key('yalda-fal')), findsNothing);
  });
}
