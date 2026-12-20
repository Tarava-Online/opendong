import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/games/games_home_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/theme/app_skin.dart';
import 'package:dongino/theme/yalda_art.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../games/games_fixtures.dart';
import 'fal_helpers.dart';

class _Harness extends FalHarness {
  _Harness(FakeGamesRepository repo) : super(gamesRepo: repo);

  @override
  List<Override> get overrides => [
    ...super.overrides,
    giftCodesOfferedProvider.overrideWithValue(false),
  ];
}

FakeGamesRepository _repo({String? falIraj}) => FakeGamesRepository()
  ..homeAnswer = GamesHome.fromJson({
    'can_open': true,
    'fal_iraj': ?falIraj,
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

Future<void> _pumpHome(
  WidgetTester tester, {
  AppSkin skin = AppSkin.classic,
  String? falIraj,
}) =>
    pumpFal(
      tester,
      _Harness(_repo(falIraj: falIraj)),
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

  testWidgets('the Iraj Mirza tile follows the fal tile, closed and spicy', (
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
    // No sepia any more, its own picture, and the badge is on the tile.
    expect(
      find.descendant(
        of: find.byKey(const Key('game-fal-iraj')),
        matching: find.byType(ColorFiltered),
      ),
      findsNothing,
    );
    final image = tester.widget<Image>(
      find.descendant(
        of: find.byKey(const Key('game-fal-iraj')),
        matching: find.byType(Image),
      ),
    );
    expect(
      (image.image as AssetImage).assetName,
      'assets/games/tiles/iraj_fal.webp',
    );
    expect(
      find.descendant(
        of: find.byKey(const Key('game-fal-iraj')),
        matching: find.text('رک ۱۸+'),
      ),
      findsOneWidget,
    );
  });

  group('the Iraj Mirza tile follows fal_iraj of the catalog', () {
    for (final (state, shown) in [
      (null, 'فال ایرج میرزا به‌زودی'), // an old server
      ('unavailable', 'فال ایرج میرزا به‌زودی'),
      ('locked', 'فال ایرج میرزا فقط برای بزرگسالان است'),
    ]) {
      testWidgets('${state ?? 'missing'}: a message, no screen', (
        tester,
      ) async {
        await _pumpHome(tester, falIraj: state);
        // The badge is there in every state.
        expect(
          find.descendant(
            of: find.byKey(const Key('game-fal-iraj')),
            matching: find.text('رک ۱۸+'),
          ),
          findsOneWidget,
        );
        await tester.tap(find.bySemanticsLabel('فال ایرج میرزا'));
        await tester.pump();
        expect(find.text(shown), findsOneWidget);
        expect(find.text('iraj-opened'), findsNothing);
      });
    }

    testWidgets('open: the tile opens the Iraj fal, no lock on the badge', (
      tester,
    ) async {
      await _pumpHome(tester, falIraj: 'open');
      expect(
        find.descendant(
          of: find.byKey(const Key('fal-iraj-tile-badge')),
          matching: find.byIcon(Icons.lock_outline),
        ),
        findsNothing,
      );
      await tester.tap(find.bySemanticsLabel('فال ایرج میرزا'));
      await tester.pumpAndSettle();
      expect(find.text('iraj-opened'), findsOneWidget);
    });

    testWidgets('the badge does the same as the tile', (tester) async {
      await _pumpHome(tester, falIraj: 'locked');
      await tester.tap(find.byKey(const Key('fal-iraj-tile-badge')));
      await tester.pump();
      expect(
        find.text('فال ایرج میرزا فقط برای بزرگسالان است'),
        findsOneWidget,
      );
    });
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
