import 'package:dongino/app.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/events/event_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:dongino/theme/app_theme.dart';
import 'package:dongino/theme/brand_logo.dart';
import 'package:dongino/theme/skin_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';

/// Loads the bundled fonts so text and icons render for real in tests.
Future<void> loadAppFonts() async {
  Future<void> load(String family, List<String> files) async {
    final loader = FontLoader(family);
    for (final f in files) {
      loader.addFont(rootBundle.load('assets/fonts/$f'));
    }
    await loader.load();
  }

  await load('Vazirmatn', [
    'Vazirmatn-Regular.ttf',
    'Vazirmatn-Medium.ttf',
    'Vazirmatn-SemiBold.ttf',
    'Vazirmatn-Bold.ttf',
  ]);
  await load('IBMPlexSansArabic', [
    'IBMPlexSansArabic-Regular.ttf',
    'IBMPlexSansArabic-Medium.ttf',
    'IBMPlexSansArabic-SemiBold.ttf',
    'IBMPlexSansArabic-Bold.ttf',
  ]);
  await load('MaterialSymbolsOutlined', ['MaterialSymbolsOutlined.ttf']);
  // Code fields use the platform `monospace` family, which the test
  // engine does not have: stand in with Vazirmatn so goldens show real glyphs.
  await load('monospace', ['Vazirmatn-Bold.ttf']);
}

/// Decodes the logo of the pumped screen. Decoding is real async work, so
/// without this a golden can be taken with an empty box in its place.
Future<void> precacheBrandLogo(WidgetTester tester) async {
  await tester.runAsync(
    () => precacheImage(
      const AssetImage(BrandLogo.asset),
      tester.element(find.byType(BrandLogo)),
    ),
  );
  await tester.pumpAndSettle();
}

void _phoneSizedView(WidgetTester tester, Brightness brightness) {
  tester.view.physicalSize = const Size(1080, 2160);
  tester.view.devicePixelRatio = 3;
  tester.platformDispatcher.platformBrightnessTestValue = brightness;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
}

/// Pumps the whole app. Without [overrides] the user is signed in (no network).
Future<void> pumpApp(
  WidgetTester tester, {
  Brightness brightness = Brightness.light,
  List<Override>? overrides,
  DateTime? now,
}) async {
  _phoneSizedView(tester, brightness);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        // A day far from Yalda unless a test asks for another one: the skin
        // follows the calendar and tests must not.
        skinClockProvider.overrideWithValue(() => now ?? DateTime(2026, 11, 1)),
        ...overrides ??
            [
              authControllerProvider.overrideWith(SignedInAuthController.new),
              groupsControllerProvider.overrideWith(FixedGroupsController.new),
              eventListProvider.overrideWith(EmptyEventListController.new),
            ],
      ],
      child: const DonginoApp(),
    ),
  );
  await tester.pumpAndSettle();
}

/// Pumps one screen inside the themed, localised (fa, RTL) app.
Future<void> pumpScreen(
  WidgetTester tester,
  Widget home, {
  List<Override> overrides = const [],
  Brightness brightness = Brightness.light,
}) async {
  _phoneSizedView(tester, brightness);
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: AppTheme.light,
        darkTheme: AppTheme.dark,
        locale: const Locale('fa'),
        supportedLocales: AppLocalizations.supportedLocales,
        localizationsDelegates: const [
          AppLocalizations.delegate,
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        home: home,
      ),
    ),
  );
  await tester.pumpAndSettle();
}
