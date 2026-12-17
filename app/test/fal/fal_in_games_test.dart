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
