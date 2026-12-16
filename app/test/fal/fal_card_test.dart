import 'package:dongino/features/fal/fal_card.dart';
import 'package:dongino/features/fal/fal_providers.dart';
import 'package:dongino/theme/app_colors.dart';
import 'package:dongino/theme/app_skin.dart';
import 'package:dongino/theme/remote_skin.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/groups.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';
import 'fal_helpers.dart';

const _card = Key('fal-card');

// Colours no built-in skin uses, to see that the card follows the theme.
const _seasonLight = Color(0xFFFFD9B0);
const _seasonDark = Color(0xFF5A3A12);

final _season = RemoteSkin(
  id: 'test-season',
  from: DateTime.utc(2026, 12, 1),
  to: DateTime.utc(2026, 12, 20),
  light: AppColors.light.copyWith(primaryContainer: _seasonLight),
  dark: AppColors.dark.copyWith(primaryContainer: _seasonDark),
  bannerBackground: const Color(0xFF000000),
  bannerTextColor: const Color(0xFFFFFFFF),
  title: const SkinText(fa: 'فصل آزمون', en: 'Test season'),
  subtitle: const SkinText(fa: 'آزمون', en: 'Test'),
);

Widget _page() => const Scaffold(body: SafeArea(child: FalCard()));

Color? _cardColor(WidgetTester tester) =>
    tester.widget<Card>(find.byKey(_card)).color;

ColorScheme _scheme(WidgetTester tester) =>
    Theme.of(tester.element(find.byKey(_card))).colorScheme;

void main() {
  testWidgets('says what it is and opens the fal', (tester) async {
    await pumpFal(tester, FalHarness(), home: _page());
    expect(find.text('فال حافظ'), findsOneWidget);
    expect(find.text('نیت کن، یک غزل بزن و برای جمع بخوان'), findsOneWidget);
    await tester.tap(find.byKey(_card));
    await tester.pumpAndSettle();
    expect(find.text('fal-opened'), findsOneWidget);
  });

  group('colours come from the theme', () {
    for (final brightness in Brightness.values) {
      testWidgets('classic, ${brightness.name}', (tester) async {
        await pumpFal(tester, FalHarness(), home: _page(), brightness: brightness);
        expect(_cardColor(tester), _scheme(tester).primaryContainer);
        expect(tester.takeException(), isNull);
      });

      testWidgets('yalda, ${brightness.name}', (tester) async {
        await pumpFal(
          tester,
          FalHarness(),
          home: _page(),
          skin: AppSkin.yalda,
          brightness: brightness,
        );
        expect(_cardColor(tester), _scheme(tester).primaryContainer);
        expect(tester.takeException(), isNull);
      });

      testWidgets('a seasonal skin, ${brightness.name}', (tester) async {
        await pumpFal(
          tester,
          FalHarness(),
          home: _page(),
          skin: AppSkin.seasonal,
          remote: _season,
          brightness: brightness,
        );
        final dark = brightness == Brightness.dark;
        expect(_cardColor(tester), dark ? _seasonDark : _seasonLight);
        expect(tester.takeException(), isNull);
      });
    }

    testWidgets('the card stays readable: text on its own container', (
      tester,
    ) async {
      await pumpFal(
        tester,
        FalHarness(),
        home: _page(),
        skin: AppSkin.seasonal,
        remote: _season,
      );
      final scheme = _scheme(tester);
      final title = tester.widget<ListTile>(find.byType(ListTile));
      expect(title.textColor, scheme.onPrimaryContainer);
      expect(title.iconColor, scheme.onPrimaryContainer);
    });
  });

  testWidgets('fits a narrow phone at text scale 1.3', (tester) async {
    await pumpFal(tester, FalHarness(), home: _page(), textScale: 1.3);
    expect(find.byKey(_card), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('is on the group screen and opens the fal there', (tester) async {
    final fakes = GroupsFakes((r) => null);
    await pumpApp(
      tester,
      overrides: [
        ...fakes.overrides,
        falPoemsProvider.overrideWith((ref) => realBook()),
      ],
    );
    await openGroupScreen(tester);
    expect(find.byKey(_card), findsOneWidget);
    await tapVisible(tester, find.byKey(_card));
    // The fal opens: nothing is known about the right to open it, so it does.
    expect(find.text('نیت کن و بزن'), findsOneWidget);
    expect(find.byKey(const Key('fal-draw')), findsOneWidget);
  });
}
