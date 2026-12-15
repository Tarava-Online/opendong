import 'package:dongino/games/room_controller.dart';
import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:dongino/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';

/// A controller on a fixed clock with a fake repository. It never polls
/// (`start` is not called), so a screen only shows what the test gives it.
class GameRig {
  GameRig() {
    controller = RoomController(
      repository: repo,
      groupId: 'g1',
      roomId: 'r1',
      clock: () => fixtureNow,
      newId: () => 'a-${++_n}',
    );
  }

  final FakeGamesRepository repo = FakeGamesRepository();
  late final RoomController controller;
  int _n = 0;

  /// The last action the screens sent.
  RecordedAction get lastAction => repo.actions.last;
}

/// Pumps [child] on a 360x640 phone (the smallest we support), right to left,
/// at text scale 1.3 unless told otherwise. A frame is pumped, not settled:
/// countdowns tick forever.
Future<void> pumpGame(
  WidgetTester tester,
  Widget child, {
  double scale = 1.3,
  Brightness brightness = Brightness.light,
  List<Override> overrides = const [],
}) async {
  tester.view.physicalSize = const Size(1080, 1920);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: AppTheme.light,
        darkTheme: AppTheme.dark,
        themeMode: brightness == Brightness.dark
            ? ThemeMode.dark
            : ThemeMode.light,
        locale: const Locale('fa'),
        supportedLocales: AppLocalizations.supportedLocales,
        localizationsDelegates: const [
          AppLocalizations.delegate,
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        builder: (context, app) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(textScaler: TextScaler.linear(scale)),
          child: app!,
        ),
        home: Scaffold(body: child),
      ),
    ),
  );
  await settleRequests(tester);
}

/// Lets fake requests of the screen answer: dio and Riverpod use timers, so the
/// clock must move a little. Not `pumpAndSettle`: countdowns tick forever.
Future<void> settleRequests(WidgetTester tester) async {
  for (var i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 1));
  }
}

/// Scrolls the page of a game down until [finder] is visible, then taps it.
Future<void> tapKey(WidgetTester tester, Key key) async {
  final finder = find.byKey(key);
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
  await tester.pump();
}

/// The text of a [Text] widget with [key].
String textOf(WidgetTester tester, Key key) =>
    tester.widget<Text>(find.byKey(key)).data ?? '';
