import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/features/games/game_style.dart';
import 'package:dongino/features/games/room_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/l10n/gen/app_localizations_fa.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import 'games_fixtures.dart';
import 'games_pump.dart';

final _fa = AppLocalizationsFa();

const _names = {
  'dice': 'قهوه‌چی',
  'wheel': 'چرخ شانس',
  'qahvechi': 'مهمان‌دار',
  'chore': 'کار خانه',
};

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
  required String mode,
  String status = 'lobby',
  bool inOptions = true,
  Map<String, Object?>? view,
}) => parseRoom(
  roomJson(
    game: 'chance',
    status: status,
    options: inOptions ? {'mode': mode} : const {},
    view: view,
    mine: const ['p1'],
    isHost: true,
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

Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await settleRequests(tester);
}

String _appBarTitle(WidgetTester tester) => tester
    .widget<Text>(
      find.descendant(of: find.byType(AppBar), matching: find.byType(Text)).first,
    )
    .data!;

void main() {
  test('titleOf names every game, and a chance mode by its own name', () {
    expect(GameTiles.titleOf(_fa, 'pantomime'), _fa.gamesNamePantomime);
    for (final e in _names.entries) {
      expect(GameTiles.titleOf(_fa, 'chance', {'mode': e.key}), e.value);
      expect(GameTiles.titleOf(_fa, 'chance', null, e.key), e.value);
      expect(GameTiles.ruleOf(_fa, 'chance', {'mode': e.key}), isNot(''));
    }
    // A mode this build does not know never shows the old umbrella name.
    expect(GameTiles.titleOf(_fa, 'chance', {'mode': 'x'}), isNot('قرعه‌کشی'));
    expect(GameTiles.titleOf(_fa, 'chance'), isNot('قرعه‌کشی'));
    expect(_fa.gamesNameChance, isNot(contains('قرعه‌کشی')));
  });

  for (final e in _names.entries) {
    testWidgets('the lobby of ${e.key} shows its name and tile', (
      tester,
    ) async {
      final repo = await _open(tester);
      repo.polls[0].answer(_room(mode: e.key));
      await tester.pump();
      expect(_appBarTitle(tester), e.value);
      expect(
        tester.widget<Text>(find.byKey(const Key('lobby-game-title'))).data,
        e.value,
      );
      final image = tester.widget<Image>(
        find.descendant(
          of: find.byKey(const Key('lobby-game-tile')),
          matching: find.byType(Image),
        ),
      );
      expect(
        (image.image as AssetImage).assetName,
        'assets/games/tiles/${e.key}.webp',
      );
      expect(find.textContaining('قرعه‌کشی'), findsNothing);
      await _unmount(tester);
    });
  }

  testWidgets('the play screen and its results show the mode name', (
    tester,
  ) async {
    var repo = await _open(tester);
    repo.polls[0].answer(
      _room(
        mode: 'wheel',
        status: 'playing',
        inOptions: false,
        view: {'phase': 'ready', 'mode': 'wheel'},
      ),
    );
    await tester.pump();
    expect(_appBarTitle(tester), 'چرخ شانس');
    expect(find.textContaining('قرعه‌کشی'), findsNothing);
    await _unmount(tester);

    repo = await _open(tester);
    repo.polls[0].answer(
      _room(
        mode: 'dice',
        status: 'finished',
        view: {'phase': 'finished', 'mode': 'dice'},
      ),
    );
    await tester.pump();
    expect(_appBarTitle(tester), 'قهوه‌چی');
    expect(
      tester.widget<Text>(find.byKey(const Key('end-title'))).data,
      _fa.gamesResTitle('قهوه‌چی'),
    );
    expect(find.textContaining('قرعه‌کشی'), findsNothing);
    await _unmount(tester);
  });
}
