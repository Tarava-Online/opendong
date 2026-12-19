import 'package:dongino/api/api_error.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/fal/iraj_fal_screen.dart';
import 'package:dongino/features/games/games_home_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/iraj_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../games/games_fixtures.dart';
import '../helpers/adult.dart';
import 'fal_helpers.dart';

IrajPoem _poem() => IrajPoem.fromJson({
  'id': 'p1',
  'title': 'عنوان آزمایشی',
  'form': 'masnavi',
  'lines': ['مصرع نخست آزمایشی', 'مصرع دوم آزمایشی'],
  'positions': [0, 1],
});

class _Harness extends FalHarness {
  _Harness(FakeGamesRepository repo, this.spy)
    : super(gamesRepo: repo, auth: () => spy);

  final AdultAuthSpy spy;

  @override
  List<Override> get overrides => [
    ...super.overrides,
    giftCodesOfferedProvider.overrideWithValue(false),
  ];
}

_Harness _harness({String falIraj = 'confirm'}) {
  final repo = FakeGamesRepository()
    ..homeAnswer = GamesHome.fromJson({
      'can_open': true,
      'fal_iraj': falIraj,
      'adult_confirmed': false,
      'games': <Object>[],
    });
  return _Harness(repo, AdultAuthSpy());
}

const _sheet = Key('adult-sheet');
const _tick = Key('adult-sheet-check');
const _confirm = Key('adult-sheet-confirm');
final _sheetFinder = find.byKey(const Key('adult-sheet-surface'));

bool _confirmEnabled(WidgetTester tester) =>
    tester.widget<FilledButton>(find.byKey(_confirm)).onPressed != null;

/// Fixed pumps, not `pumpAndSettle`: the Iraj screen shows a spinner while the
/// sheet is open, and a spinner never settles.
Future<void> _pumpFor(WidgetTester tester) async {
  for (var i = 0; i < 6; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> _tickAndConfirm(WidgetTester tester) async {
  await tester.tap(find.byKey(_tick));
  await _pumpFor(tester);
  await tester.tap(find.byKey(_confirm));
  await _pumpFor(tester);
}

Future<void> _pumpIraj(WidgetTester tester, _Harness h) async {
  await pumpFal(tester, h, home: const IrajFalScreen(), settle: false);
  await _pumpFor(tester);
}

double _contrast(Color a, Color b) {
  final la = a.computeLuminance();
  final lb = b.computeLuminance();
  return (la > lb ? la + 0.05 : lb + 0.05) / (la > lb ? lb + 0.05 : la + 0.05);
}

void main() {
  for (final brightness in Brightness.values) {
    testWidgets('the sheet is readable and its disabled button visible '
        '($brightness)', (tester) async {
      final h = _harness();
      await pumpFal(
        tester,
        h,
        home: const GamesHomeScreen(),
        brightness: brightness,
      );
      await tester.tap(find.byKey(const Key('game-fal-iraj')));
      await tester.pumpAndSettle();
      final surface = tester.widget<Material>(
        find.byKey(const Key('adult-sheet-surface')),
      );
      final background = surface.color!;
      for (final text in [
        find.text('تأیید سن'),
        find.textContaining('محتوای +۱۸ فقط برای بزرگسالان است'),
        find.text('بالای ۱۸ سال دارم'),
      ]) {
        final color = tester.widget<RichText>(
          find.descendant(
            of: find.descendant(of: _sheetFinder, matching: text).first,
            matching: find.byType(RichText),
          ).first,
        ).text.style!.color!;
        expect(_contrast(color, background), greaterThanOrEqualTo(4.5));
      }
      // The disabled «تأیید»: its text still reads, its fill differs.
      expect(_confirmEnabled(tester), isFalse);
      final style = tester.widget<FilledButton>(find.byKey(_confirm)).style!;
      final fg = style.foregroundColor!.resolve({WidgetState.disabled})!;
      final bg = style.backgroundColor!.resolve({WidgetState.disabled})!;
      final onSheet = Color.alphaBlend(bg, background);
      expect(_contrast(Color.alphaBlend(fg, onSheet), onSheet),
          greaterThanOrEqualTo(3));
      expect(onSheet, isNot(background));
    });
  }

  group('the Iraj tile in the state «confirm»', () {
    testWidgets('the sheet needs the tick; confirming calls the server, '
        'refreshes the catalog and opens the fal', (tester) async {
      final h = _harness();
      await pumpFal(tester, h, home: const GamesHomeScreen());
      expect(find.text('fal-opened'), findsNothing);
      final before = h.gamesRepo.homeCalls;

      await tester.tap(find.byKey(const Key('game-fal-iraj')));
      await tester.pumpAndSettle();
      expect(find.byKey(_sheet), findsOneWidget);
      expect(find.text('تأیید سن'), findsOneWidget);
      expect(find.textContaining('محتوای +۱۸ فقط برای بزرگسالان است'),
          findsOneWidget);
      expect(find.text('بالای ۱۸ سال دارم'), findsOneWidget);
      expect(find.text('انصراف'), findsOneWidget);

      // Not ticked: «تأیید» does nothing.
      expect(_confirmEnabled(tester), isFalse);
      await tester.tap(find.byKey(_confirm), warnIfMissed: false);
      await tester.pumpAndSettle();
      expect(h.spy.confirms, 0);

      await _tickAndConfirm(tester);
      expect(h.spy.confirms, 1);
      expect(h.gamesRepo.homeCalls, greaterThan(before));
      expect(find.byKey(_sheet), findsNothing);
      expect(find.text('iraj-opened'), findsOneWidget);
    });

    testWidgets('a cancelled sheet does nothing', (tester) async {
      final h = _harness();
      await pumpFal(tester, h, home: const GamesHomeScreen());
      await tester.tap(find.byKey(const Key('game-fal-iraj')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('adult-sheet-cancel')));
      await tester.pumpAndSettle();
      expect(find.byKey(_sheet), findsNothing);
      expect(find.text('iraj-opened'), findsNothing);
      expect(h.spy.confirms, 0);
    });

    testWidgets('a failed confirmation stays on the sheet with the error', (
      tester,
    ) async {
      final h = _harness();
      await pumpFal(tester, h, home: const GamesHomeScreen());
      await tester.tap(find.byKey(const Key('game-fal-iraj')));
      await tester.pumpAndSettle();
      h.spy.failure = const ApiException(ApiErrorCode.network);
      await _tickAndConfirm(tester);
      expect(find.byKey(const Key('adult-sheet-error')), findsOneWidget);
      expect(find.byKey(_sheet), findsOneWidget);
      expect(find.text('iraj-opened'), findsNothing);
    });
  });

  group('the Iraj screen', () {
    testWidgets('adult_confirmation_required: the sheet, then one more fetch', (
      tester,
    ) async {
      final h = _harness(falIraj: 'open');
      h.gamesRepo.irajAnswers.add(_poem());
      h.gamesRepo.irajGate = () => !h.spy.confirmed;
      await _pumpIraj(tester, h);
      expect(find.byKey(_sheet), findsOneWidget);
      expect(h.gamesRepo.irajCalls, 1);

      await _tickAndConfirm(tester);
      expect(h.spy.confirms, 1);
      expect(h.gamesRepo.irajCalls, 2);
      expect(find.text('عنوان آزمایشی'), findsOneWidget);
      expect(find.byKey(const Key('iraj-error')), findsNothing);
    });

    testWidgets('a cancelled sheet leaves the error and no second fetch', (
      tester,
    ) async {
      final h = _harness(falIraj: 'open');
      h.gamesRepo.irajAnswers.add(_poem());
      h.gamesRepo.irajGate = () => !h.spy.confirmed;
      await _pumpIraj(tester, h);
      await tester.tap(find.byKey(const Key('adult-sheet-cancel')));
      await _pumpFor(tester);
      expect(h.gamesRepo.irajCalls, 1);
      expect(find.byKey(const Key('iraj-error')), findsOneWidget);
      expect(find.text('عنوان آزمایشی'), findsNothing);
    });

    testWidgets('asked once: a second refusal is an error, not a loop', (
      tester,
    ) async {
      final h = _harness(falIraj: 'open');
      h.gamesRepo.irajAnswers.add(_poem());
      // The server keeps refusing, whatever the account says.
      h.gamesRepo.irajGate = () => true;
      await _pumpIraj(tester, h);
      await _tickAndConfirm(tester);
      expect(h.gamesRepo.irajCalls, 2);
      expect(find.byKey(_sheet), findsNothing);
      expect(find.byKey(const Key('iraj-error')), findsOneWidget);
    });
  });
}
