import 'dart:async';
import 'dart:convert';

import 'package:dongino/features/fal/fal_access.dart';
import 'package:dongino/features/fal/fal_store.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import 'fal_helpers.dart';

const _wish = Key('fal-wish');
const _poem = Key('fal-poem');
const _draw = Key('fal-draw');
const _new = Key('fal-new');
const _share = Key('fal-share');
const _for = Key('fal-for');
const _forTitle = Key('fal-for-title');

void main() {
  group('the wish page', () {
    testWidgets('asks for a wish and shows only the way to draw', (tester) async {
      await pumpFal(tester, FalHarness());
      expect(find.text('نیت کن و بزن'), findsOneWidget);
      expect(find.byKey(_wish), findsOneWidget);
      expect(find.byKey(_draw), findsOneWidget);
      expect(find.byKey(_poem), findsNothing);
      expect(find.byKey(_new), findsNothing);
      expect(find.byKey(_share), findsNothing);
      expect(find.byKey(_for), findsOneWidget);
      expect(find.text('فال فقط برای سرگرمی است'), findsOneWidget);
    });

    testWidgets('waits for the right to open before showing anything', (
      tester,
    ) async {
      final pending = Completer<FalAccess>();
      await pumpFal(
        tester,
        FalHarness(pendingAccess: pending.future),
        settle: false,
      );
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(find.byKey(_wish), findsNothing);
      pending.complete(FalAccess.open);
      await tester.pumpAndSettle();
      expect(find.byKey(_wish), findsOneWidget);
    });
  });

  group('drawing', () {
    testWidgets('turns the page to a ghazal with its number and meaning', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tapDraw(tester);
      expect(find.byKey(_poem), findsOneWidget);
      expect(find.byKey(_wish), findsNothing);
      // Persian digits.
      expect(poemHeading(tester), 'غزل شمارهٔ ۱۳');
      expect(find.text('مصرع نخست 1 الف'), findsOneWidget);
      expect(find.text('مصرع دوم 1 ب'), findsOneWidget);
      expect(
        find.text('برداشت شمارهٔ 1 برای آزمون. جملهٔ دوم هم هست.'),
        findsOneWidget,
      );
      expect(find.byKey(_new), findsOneWidget);
      expect(find.byKey(_share), findsOneWidget);
      expect(find.byKey(_draw), findsNothing);
      expect(find.text('فال فقط برای سرگرمی است'), findsOneWidget);
    });

    testWidgets('the page turns slowly: the wish stays until the middle', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tester.tap(find.byKey(_draw));
      await settleMicrotasks(tester);
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.byKey(_wish), findsOneWidget);
      expect(find.byKey(_poem), findsNothing);
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(_poem), findsOneWidget);
      expect(find.byKey(_wish), findsNothing);
      await tester.pumpAndSettle();
      expect(find.byKey(_poem), findsOneWidget);
      expect(find.byKey(_new), findsOneWidget);
    });

    testWidgets('with reduced motion the poem is there at once', (tester) async {
      await pumpFal(
        tester,
        FalHarness(poems: samplePoems(1)),
        reduceMotion: true,
      );
      await tester.tap(find.byKey(_draw));
      await settleMicrotasks(tester);
      // No time has passed and no page is turning.
      expect(find.byKey(_poem), findsOneWidget);
      expect(find.byKey(_wish), findsNothing);
      expect(find.byKey(_new), findsOneWidget);
    });

    testWidgets('the buttons wait while the page turns', (tester) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tester.tap(find.byKey(_draw));
      await settleMicrotasks(tester);
      await tester.pump(const Duration(milliseconds: 100));
      expect(
        tester.widget<FilledButton>(find.byKey(_draw)).onPressed,
        isNull,
      );
      await tester.pumpAndSettle();
      expect(tester.widget<FilledButton>(find.byKey(_new)).onPressed, isNotNull);
    });

    testWidgets('no poem repeats until all were shown', (tester) async {
      for (var seed = 1; seed <= 3; seed++) {
        final harness = FalHarness(seed: seed);
        await pumpFal(tester, harness);
        await tapDraw(tester);
        final seen = [poemHeading(tester)];
        await tapNew(tester);
        seen.add(poemHeading(tester));
        await tapNew(tester);
        seen.add(poemHeading(tester));
        expect(seen.toSet(), hasLength(3), reason: 'seed $seed: $seen');
        // The next round starts with another poem than the last one.
        await tapNew(tester);
        expect(poemHeading(tester), isNot(seen.last), reason: 'seed $seed');
        await tester.pumpWidget(const SizedBox());
      }
    });

    testWidgets('the round is kept in the local store', (tester) async {
      final kv = MemoryKeyValueStore();
      await pumpFal(tester, FalHarness(kv: kv));
      await tapDraw(tester);
      final stored = jsonDecode(kv.data[FalStore.shownKey]!) as List;
      expect(stored, hasLength(1));
      await tapNew(tester);
      expect(jsonDecode(kv.data[FalStore.shownKey]!) as List, hasLength(2));
    });

    testWidgets('a round begun earlier goes on after the app was closed', (
      tester,
    ) async {
      final kv = MemoryKeyValueStore({
        FalStore.shownKey: jsonEncode(['hafez-1', 'hafez-2']),
      });
      await pumpFal(tester, FalHarness(kv: kv));
      await tapDraw(tester);
      // Only the third poem is left.
      expect(poemHeading(tester), 'غزل شمارهٔ ۳۳');
      expect(
        jsonDecode(kv.data[FalStore.shownKey]!) as List,
        ['hafez-1', 'hafez-2', 'hafez-3'],
      );
    });

    testWidgets('a store that fails does not stop the fal or repeat a poem', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness(kv: ThrowingKeyValueStore()));
      await tapDraw(tester);
      final seen = [poemHeading(tester)];
      await tapNew(tester);
      seen.add(poemHeading(tester));
      await tapNew(tester);
      seen.add(poemHeading(tester));
      expect(seen.toSet(), hasLength(3));
      expect(tester.takeException(), isNull);
    });

    testWidgets('the real book draws a poem with no network at all', (
      tester,
    ) async {
      final harness = FalHarness(bundled: true);
      await pumpFal(tester, harness);
      await tapDraw(tester);
      expect(find.byKey(_poem), findsOneWidget);
      expect(find.byKey(const Key('fal-meaning')), findsOneWidget);
      expect(harness.adapter.requests, isEmpty);
    });
  });

  group('sharing', () {
    testWidgets('sends the poem and its meaning as text', (tester) async {
      final harness = FalHarness(poems: samplePoems(1));
      await pumpFal(tester, harness);
      await tapDraw(tester);
      await tester.tap(find.byKey(_share));
      await tester.pumpAndSettle();
      expect(harness.shared, hasLength(1));
      final text = harness.shared.single;
      expect(text, startsWith('فال حافظ، غزل ۱۳\n'));
      expect(text, contains('مصرع نخست 1 الف\nمصرع دوم 1 الف'));
      expect(text, contains('برداشت شمارهٔ 1 برای آزمون.'));
      expect(text, isNot(contains('فال برای')));
    });
  });

  group('for the group', () {
    Future<void> openSheet(WidgetTester tester) async {
      await tester.tap(find.byKey(_for));
      await tester.pumpAndSettle();
    }

    testWidgets('lists the active people of the group', (tester) async {
      await pumpFal(tester, FalHarness());
      await openSheet(tester);
      expect(find.text('فال برای کیست؟'), findsOneWidget);
      for (final name in ['علی', 'رضا', 'سارا', 'نیکا', 'برای همه']) {
        expect(find.text(name), findsOneWidget, reason: name);
      }
    });

    testWidgets('shows who it is for as a title, also in the shared text', (
      tester,
    ) async {
      final harness = FalHarness(poems: samplePoems(1));
      await pumpFal(tester, harness);
      await openSheet(tester);
      await tester.tap(find.byKey(const Key('fal-person-p2')));
      await tester.pumpAndSettle();
      expect(find.byKey(_forTitle), findsOneWidget);
      expect(find.text('فال برای رضا'), findsOneWidget);
      await tapDraw(tester);
      // The title stays over the poem.
      expect(find.text('فال برای رضا'), findsOneWidget);
      await tester.tap(find.byKey(_share));
      await tester.pumpAndSettle();
      expect(harness.shared.single.split('\n')[1], 'فال برای رضا');
    });

    testWidgets('the title is not kept anywhere', (tester) async {
      final kv = MemoryKeyValueStore();
      await pumpFal(tester, FalHarness(kv: kv));
      await openSheet(tester);
      await tester.tap(find.byKey(const Key('fal-person-p3')));
      await tester.pumpAndSettle();
      await tapDraw(tester);
      expect(kv.data.values.where((v) => v.contains('سارا')), isEmpty);
      expect(kv.data.values.where((v) => v.contains('p3')), isEmpty);
    });

    testWidgets('"for everyone" takes the title away', (tester) async {
      await pumpFal(tester, FalHarness());
      await openSheet(tester);
      await tester.tap(find.byKey(const Key('fal-person-p1')));
      await tester.pumpAndSettle();
      expect(find.byKey(_forTitle), findsOneWidget);
      await openSheet(tester);
      await tester.tap(find.byKey(const Key('fal-person-everyone')));
      await tester.pumpAndSettle();
      expect(find.byKey(_forTitle), findsNothing);
    });

    testWidgets('closing the sheet changes nothing', (tester) async {
      await pumpFal(tester, FalHarness());
      await openSheet(tester);
      await tester.tap(find.byKey(const Key('fal-person-p1')));
      await tester.pumpAndSettle();
      await openSheet(tester);
      await tester.tapAt(const Offset(10, 10));
      await tester.pumpAndSettle();
      expect(find.text('فال برای علی'), findsOneWidget);
    });

    testWidgets('an offline phone says so and opens no sheet', (tester) async {
      final harness = FalHarness()..peopleFail = true;
      await pumpFal(tester, harness);
      await tester.tap(find.byKey(_for));
      await tester.pumpAndSettle();
      expect(find.byType(SnackBar), findsOneWidget);
      expect(find.text('فال برای کیست؟'), findsNothing);
      // The fal itself still works.
      await tapDraw(tester);
      expect(find.byKey(_poem), findsOneWidget);
    });
  });

  group('the closed state', () {
    testWidgets('shows the way to the purchase and to a gift code', (
      tester,
    ) async {
      await pumpFal(
        tester,
        FalHarness(access: FalAccess.locked, giftEntry: true),
      );
      expect(find.byKey(const Key('fal-locked')), findsOneWidget);
      expect(find.text('فال حافظ هنوز بسته است'), findsOneWidget);
      expect(find.byKey(_wish), findsNothing);
      expect(find.byKey(_draw), findsNothing);
      expect(find.byKey(const Key('fal-unlock')), findsOneWidget);
      expect(find.byKey(const Key('fal-gift')), findsOneWidget);
    });

    testWidgets('the purchase button opens the purchase screen', (tester) async {
      await pumpFal(tester, FalHarness(access: FalAccess.locked));
      await tester.tap(find.byKey(const Key('fal-unlock')));
      await tester.pumpAndSettle();
      expect(find.text('billing-opened'), findsOneWidget);
    });

    testWidgets('the gift button opens the gift screen', (tester) async {
      await pumpFal(
        tester,
        FalHarness(access: FalAccess.locked, giftEntry: true),
      );
      await tester.tap(find.byKey(const Key('fal-gift')));
      await tester.pumpAndSettle();
      expect(find.text('gift-opened'), findsOneWidget);
    });

    testWidgets('offers only what this build and group can do', (tester) async {
      final harness = FalHarness(access: FalAccess.locked);
      harness.billing.client.supported = false;
      await pumpFal(tester, harness);
      expect(find.byKey(const Key('fal-locked')), findsOneWidget);
      expect(find.byKey(const Key('fal-unlock')), findsNothing);
      expect(find.byKey(const Key('fal-gift')), findsNothing);
    });
  });

  group('layout', () {
    Finder verseText(String text) => find.text(text);

    testWidgets('stacked on a narrow phone (360x640)', (tester) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tapDraw(tester);
      expect(find.byKey(const Key('fal-stacked')), findsOneWidget);
      expect(find.byKey(const Key('fal-two-columns')), findsNothing);
      final first = tester.getCenter(verseText('مصرع نخست 1 الف'));
      final second = tester.getCenter(verseText('مصرع دوم 1 الف'));
      expect(second.dy, greaterThan(first.dy));
      // Centred on the page.
      expect(first.dx, closeTo(180, 1));
      expect(second.dx, closeTo(180, 1));
    });

    testWidgets('stacked on a wide phone held upright (412x732)', (
      tester,
    ) async {
      await pumpFal(
        tester,
        FalHarness(poems: samplePoems(1)),
        size: const Size(412, 732),
      );
      await tapDraw(tester);
      expect(find.byKey(const Key('fal-stacked')), findsOneWidget);
      expect(find.byKey(const Key('fal-two-columns')), findsNothing);
    });

    testWidgets('two columns on a landscape page, the first on the right', (
      tester,
    ) async {
      await pumpFal(
        tester,
        FalHarness(poems: samplePoems(1)),
        size: const Size(800, 1000),
      );
      await tapDraw(tester);
      expect(find.byKey(const Key('fal-two-columns')), findsOneWidget);
      final first = tester.getCenter(verseText('مصرع نخست 1 الف'));
      final second = tester.getCenter(verseText('مصرع دوم 1 الف'));
      expect(first.dx, greaterThan(second.dx));
      expect(first.dy, closeTo(second.dy, 1));
    });

    testWidgets('text scale 1.3 is stacked on both phones', (tester) async {
      for (final size in const [Size(360, 640), Size(412, 732)]) {
        await pumpFal(
          tester,
          FalHarness(poems: [longPoem()]),
          size: size,
          textScale: 1.3,
        );
        await tapDraw(tester);
        expect(find.byKey(const Key('fal-stacked')), findsOneWidget);
        expect(tester.takeException(), isNull, reason: '$size');
        await tester.pumpWidget(const SizedBox());
      }
    });

    for (final brightness in Brightness.values) {
      testWidgets('a long ghazal fits at 360x640, ${brightness.name}', (
        tester,
      ) async {
        await pumpFal(
          tester,
          FalHarness(poems: [longPoem()]),
          brightness: brightness,
          textScale: 1.3,
        );
        await tapDraw(tester);
        // Everything is reachable by scrolling and nothing overflows.
        await tester.scrollUntilVisible(
          find.byKey(const Key('fal-disclaimer')),
          200,
          scrollable: find.byType(Scrollable).first,
        );
        expect(find.byKey(const Key('fal-disclaimer')), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }

    testWidgets('the page takes its colours from the theme', (tester) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tapDraw(tester);
      final scheme = Theme.of(tester.element(find.byKey(_poem))).colorScheme;
      final box = tester.widget<DecoratedBox>(
        find
            .descendant(
              of: find.byKey(_poem),
              matching: find.byType(DecoratedBox),
            )
            .first,
      );
      expect((box.decoration as BoxDecoration).color, scheme.surfaceContainer);
    });
  });
}
