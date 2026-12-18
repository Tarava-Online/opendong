import 'dart:async';
import 'dart:convert';

import 'package:dongino/features/fal/fal_access.dart';
import 'package:dongino/features/fal/fal_share.dart';
import 'package:dongino/features/fal/fal_store.dart';
import 'package:dongino/features/fal/hafez.dart';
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
    testWidgets('sends a picture with the poem and its meaning as the text', (
      tester,
    ) async {
      final harness = FalHarness(poems: samplePoems(1));
      await pumpFal(tester, harness);
      await tapDraw(tester);
      await tapVisible(tester, find.byKey(_share));
      await tester.pumpAndSettle();
      expect(harness.shared, isEmpty);
      expect(harness.sharedImages, hasLength(1));
      final sent = harness.sharedImages.single;
      expect(sent.png, FalHarness.fakePng);
      expect(sent.text, startsWith('فال حافظ، غزل ۱۳\n'));
      expect(sent.text, contains('مصرع نخست 1 الف\nمصرع دوم 1 الف'));
      expect(sent.text, contains('برداشت شمارهٔ 1 برای آزمون.'));
      expect(sent.text, isNot(contains('فال برای')));
    });

    testWidgets('the picture is a card of the poem, its meaning and a footer', (
      tester,
    ) async {
      final harness = FalHarness(poems: samplePoems(1));
      await pumpFal(tester, harness);
      await tapDraw(tester);
      await tapVisible(tester, find.byKey(_share));
      await tester.pumpAndSettle();
      final card = harness.cards.single as FalShareCard;
      expect(card.heading, 'فال حافظ');
      expect(card.forLine, isNull);
      expect(card.meaningTitle, 'تفسیر فال');
      expect(card.footer, 'دونگینو · فقط برای سرگرمی');
      expect(card.poem.number, 13);
      expect(FalShareCard.width, 1080);
    });

    testWidgets('the card says who the fal is for', (tester) async {
      final harness = FalHarness(poems: samplePoems(1));
      await pumpFal(tester, harness);
      await tapVisible(tester, find.byKey(_for));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('fal-person-p2')));
      await tester.pumpAndSettle();
      await tapDraw(tester);
      await tapVisible(tester, find.byKey(_share));
      await tester.pumpAndSettle();
      expect((harness.cards.single as FalShareCard).forLine, 'فال برای رضا');
    });

    testWidgets('falls back to the text when the picture cannot be made', (
      tester,
    ) async {
      final harness = FalHarness(poems: samplePoems(1))..captureFails = true;
      await pumpFal(tester, harness);
      await tapDraw(tester);
      await tapVisible(tester, find.byKey(_share));
      await tester.pumpAndSettle();
      expect(harness.sharedImages, isEmpty);
      expect(harness.shared, hasLength(1));
      expect(harness.shared.single, startsWith('فال حافظ، غزل ۱۳\n'));
      expect(tester.takeException(), isNull);
    });

    testWidgets('falls back to the text when the share sheet refuses the picture', (
      tester,
    ) async {
      final harness = FalHarness(poems: samplePoems(1))..imageShareFails = true;
      await pumpFal(tester, harness);
      await tapDraw(tester);
      await tapVisible(tester, find.byKey(_share));
      await tester.pumpAndSettle();
      expect(harness.shared, hasLength(1));
      expect(harness.shared.single, contains('برداشت شمارهٔ 1 برای آزمون.'));
    });

    testWidgets('the smaller action sends only the text', (tester) async {
      final harness = FalHarness(poems: samplePoems(1));
      await pumpFal(tester, harness);
      await tapDraw(tester);
      await tapVisible(tester, find.byKey(const Key('fal-share-text')));
      await tester.pumpAndSettle();
      expect(harness.cards, isEmpty);
      expect(harness.sharedImages, isEmpty);
      expect(harness.shared, hasLength(1));
      final text = harness.shared.single;
      expect(text, startsWith('فال حافظ، غزل ۱۳\n'));
      expect(text, isNot(contains('فال برای')));
    });

    testWidgets('the buttons are named', (tester) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tapDraw(tester);
      expect(find.text('فرستادن فال'), findsOneWidget);
      expect(find.text('فرستادن متن'), findsOneWidget);
    });
  });

  group('the readings', () {
    testWidgets('three parts under the page, in order', (tester) async {
      await pumpFal(tester, FalHarness(poems: [richPoem()]));
      await tapDraw(tester);
      expect(find.text('تفسیر فال'), findsOneWidget);
      expect(find.text('معنی غزل'), findsOneWidget);
      expect(find.byKey(const Key('fal-meaning')), findsOneWidget);
      expect(find.text('خلاصهٔ معنی غزل برای آزمون.'), findsOneWidget);
      expect(find.text('یک برداشت ساده'), findsNothing);
      expect(
        tester.getTopLeft(find.byKey(const Key('fal-meaning'))).dy,
        lessThan(tester.getTopLeft(find.byKey(const Key('fal-summary'))).dy),
      );
    });

    testWidgets('an AI summary says so and may be wrong', (tester) async {
      await pumpFal(tester, FalHarness(poems: [richPoem()]));
      await tapDraw(tester);
      expect(
        find.text('از گنجور، نوشتهٔ هوش مصنوعی؛ ممکن است دقیق نباشد'),
        findsOneWidget,
      );
      expect(find.text('از گنجور، نوشتهٔ کاربران گنجور'), findsNothing);
    });

    testWidgets('a summary by users has its own caption', (tester) async {
      await pumpFal(
        tester,
        FalHarness(poems: [richPoem(summaryByAi: false)]),
      );
      await tapDraw(tester);
      expect(find.text('از گنجور، نوشتهٔ کاربران گنجور'), findsOneWidget);
      expect(
        find.text('از گنجور، نوشتهٔ هوش مصنوعی؛ ممکن است دقیق نباشد'),
        findsNothing,
      );
    });

    testWidgets('the link opens the page on Ganjoor in the browser', (
      tester,
    ) async {
      final harness = FalHarness(poems: [richPoem()]);
      await pumpFal(tester, harness);
      await tapDraw(tester);
      expect(find.text('ganjoor.net/hafez/ghazal/sh7'), findsOneWidget);
      await tester.ensureVisible(find.byKey(const Key('fal-source-link')));
      await tester.tap(find.byKey(const Key('fal-source-link')));
      await tester.pumpAndSettle();
      expect(harness.opened, [Uri.parse('https://ganjoor.net/hafez/ghazal/sh7')]);
    });

    testWidgets('a poem without the new keys shows only the reading', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tapDraw(tester);
      expect(find.text('تفسیر فال'), findsOneWidget);
      expect(find.byKey(const Key('fal-meaning')), findsOneWidget);
      expect(find.text('معنی غزل'), findsNothing);
      expect(find.byKey(const Key('fal-summary')), findsNothing);
      expect(find.byKey(const Key('fal-summary-by')), findsNothing);
      expect(find.byKey(const Key('fal-source-link')), findsNothing);
      expect(find.byKey(const Key('fal-couplet-hint')), findsNothing);
      expect(find.byKey(const Key('fal-verse-0')), findsNothing);
    });

    testWidgets('a summary without a page has no link', (tester) async {
      const poem = FalPoem(
        id: 'p',
        number: 1,
        verses: [(first: 'الف', second: 'ب')],
        meaning: 'برداشت. دوم.',
        summary: 'خلاصه',
      );
      await pumpFal(tester, FalHarness(poems: [poem]));
      await tapDraw(tester);
      expect(find.byKey(const Key('fal-summary')), findsOneWidget);
      expect(find.byKey(const Key('fal-source-link')), findsNothing);
    });

    testWidgets('tapping a couplet shows and hides its meaning', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness(poems: [richPoem()]));
      await tapDraw(tester);
      expect(find.text('روی هر بیت بزن تا معنی‌اش را ببینی'), findsOneWidget);
      expect(find.text('معنی بیت اول'), findsNothing);
      await tester.tap(find.byKey(const Key('fal-verse-0')));
      await tester.pumpAndSettle();
      expect(find.text('معنی بیت اول'), findsOneWidget);
      expect(find.text('معنی بیت دوم'), findsNothing);
      // The AI tag is on the verse whose meaning an AI wrote.
      expect(find.byKey(const Key('fal-couplet-ai-0')), findsOneWidget);
      expect(find.text('هوش مصنوعی'), findsOneWidget);
      await tester.tap(find.byKey(const Key('fal-verse-1')));
      await tester.pumpAndSettle();
      expect(find.text('معنی بیت دوم'), findsOneWidget);
      expect(find.byKey(const Key('fal-couplet-ai-1')), findsNothing);
      await tester.tap(find.byKey(const Key('fal-verse-0')));
      await tester.pumpAndSettle();
      expect(find.text('معنی بیت اول'), findsNothing);
    });

    testWidgets('a new fal closes the open meanings', (tester) async {
      await pumpFal(tester, FalHarness(poems: [richPoem()]));
      await tapDraw(tester);
      await tester.tap(find.byKey(const Key('fal-verse-0')));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.byKey(_new));
      await tapNew(tester);
      expect(find.text('معنی بیت اول'), findsNothing);
    });

    testWidgets('the real book has the new parts for its first ghazal', (
      tester,
    ) async {
      final first = realBook().first;
      await pumpFal(tester, FalHarness(poems: [first]));
      await tapDraw(tester);
      expect(find.byKey(const Key('fal-meaning')), findsOneWidget);
      if (first.summary != null) {
        expect(find.byKey(const Key('fal-summary')), findsOneWidget);
      }
    });
  });

  group('Iraj Mirza, closed', () {
    testWidgets('a two-option selector, the second one locked', (tester) async {
      await pumpFal(tester, FalHarness());
      expect(find.byKey(const Key('fal-author-hafez')), findsOneWidget);
      expect(find.text('حافظ'), findsOneWidget);
      expect(find.text('ایرج میرزا'), findsOneWidget);
      expect(
        find.descendant(
          of: find.byKey(const Key('fal-iraj-badge')),
          matching: find.text('+۱۸'),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const Key('fal-iraj-badge')),
          matching: find.byIcon(Icons.lock_outline),
        ),
        findsOneWidget,
      );
    });

    testWidgets('tapping it says it is coming and changes nothing', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness());
      await tester.tap(find.byKey(const Key('fal-author-iraj')));
      await tester.pumpAndSettle();
      expect(
        find.text('فال ایرج میرزا به‌زودی، فقط برای بزرگسالان'),
        findsOneWidget,
      );
      expect(find.byKey(_wish), findsOneWidget);
      expect(find.byKey(_draw), findsOneWidget);
    });
  });

  group('the scene', () {
    testWidgets('lapis background in light and in dark mode', (tester) async {
      for (final brightness in Brightness.values) {
        await pumpFal(tester, FalHarness(), brightness: brightness);
        final scaffold = tester.widget<Scaffold>(find.byType(Scaffold).first);
        final context = tester.element(find.byType(Scaffold).first);
        expect(
          Theme.of(context).scaffoldBackgroundColor,
          const Color(0xFF14213D),
          reason: brightness.name,
        );
        expect(scaffold.appBar, isNotNull);
        await tester.pumpWidget(const SizedBox());
      }
    });
  });

  group('for the group', () {
    Future<void> openSheet(WidgetTester tester) async {
      await tapVisible(tester, find.byKey(_for));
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
      await tapVisible(tester, find.byKey(_share));
      await tester.pumpAndSettle();
      expect(harness.sharedImages.single.text.split('\n')[1], 'فال برای رضا');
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
      await tapVisible(tester, find.byKey(_for));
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

    testWidgets('the second hemistich is below the first and indented', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tapDraw(tester);
      final first = tester.getTopRight(verseText('مصرع نخست 1 الف'));
      final second = tester.getTopRight(verseText('مصرع دوم 1 الف'));
      expect(second.dy, greaterThan(first.dy));
      // RTL: the start edge is the right one; the second is moved in from it.
      expect(second.dx, lessThan(first.dx - 10));
    });

    testWidgets('the verses are dark ink, semi bold', (tester) async {
      await pumpFal(tester, FalHarness(poems: samplePoems(1)));
      await tapDraw(tester);
      final style = tester.widget<Text>(verseText('مصرع نخست 1 الف')).style!;
      expect(style.color, const Color(0xFF2B1B0E));
      expect(style.fontWeight, FontWeight.w600);
      expect(style.fontFamily, 'Vazirmatn');
    });

    testWidgets('no overflow with every part open at 360x640, scale 1.3', (
      tester,
    ) async {
      final poem = FalPoem(
        id: 'long-rich',
        number: 99,
        verses: longPoem().verses.take(6).toList(),
        meaning: longPoem().meaning,
        summary: 'خلاصهٔ بلند ' * 40,
        coupletMeanings: [for (var i = 0; i < 6; i++) 'معنی بیت $i ' * 12],
        coupletsByAi: List.filled(6, true),
        sourceUrl: '/hafez/ghazal/sh99',
      );
      await pumpFal(
        tester,
        FalHarness(poems: [poem]),
        textScale: 1.3,
      );
      await tapDraw(tester);
      for (var i = 0; i < 6; i++) {
        await tester.ensureVisible(find.byKey(Key('fal-verse-$i')));
        await tester.tap(find.byKey(Key('fal-verse-$i')));
        await tester.pumpAndSettle();
      }
      await tester.scrollUntilVisible(
        find.byKey(const Key('fal-disclaimer')),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('both phones at text scale 1.3 draw without overflow', (
      tester,
    ) async {
      for (final size in const [Size(360, 640), Size(412, 732)]) {
        await pumpFal(
          tester,
          FalHarness(poems: [longPoem()]),
          size: size,
          textScale: 1.3,
        );
        await tapDraw(tester);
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

    testWidgets('the page is a framed page that grows with a long poem', (
      tester,
    ) async {
      await pumpFal(tester, FalHarness(poems: [longPoem()]));
      await tapDraw(tester);
      final page = tester.getSize(find.byKey(_poem));
      expect(page.height, greaterThan(page.width * 1.5));
    });
  });
}
