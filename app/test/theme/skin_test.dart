import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/profile/appearance_tile.dart';
import 'package:dongino/theme/app_skin.dart';
import 'package:dongino/theme/app_theme.dart';
import 'package:dongino/theme/skin_providers.dart';
import 'package:dongino/theme/yalda_art.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

void main() {
  setUpAll(loadAppFonts);

  test('the season is 25 Azar to 3 Dey, both included', () {
    // 25 Azar 1405 is 16 December 2026, 3 Dey is 24 December.
    expect(isYaldaSeason(DateTime(2026, 12, 15, 23, 59)), isFalse);
    expect(isYaldaSeason(DateTime(2026, 12, 16)), isTrue);
    expect(isYaldaSeason(DateTime(2026, 12, 21)), isTrue);
    expect(isYaldaSeason(DateTime(2026, 12, 24, 23, 59)), isTrue);
    expect(isYaldaSeason(DateTime(2026, 12, 25)), isFalse);
    // It comes back the next year.
    expect(isYaldaSeason(DateTime(2027, 12, 21)), isTrue);
  });

  test('a picked skin beats the calendar', () {
    final july = DateTime(2026, 7, 1);
    final yaldaNight = DateTime(2026, 12, 21);
    expect(resolveSkin(SkinChoice.auto, july), AppSkin.classic);
    expect(resolveSkin(SkinChoice.auto, yaldaNight), AppSkin.yalda);
    expect(resolveSkin(SkinChoice.classic, yaldaNight), AppSkin.classic);
    expect(resolveSkin(SkinChoice.yalda, july), AppSkin.yalda);
  });

  test('credit and debt colours are the same in every skin', () {
    for (final (classic, yalda) in [
      (AppTheme.light, AppTheme.lightFor(AppSkin.yalda)),
      (AppTheme.dark, AppTheme.darkFor(AppSkin.yalda)),
    ]) {
      List<Color> meaning(ColorScheme s) => [
        s.secondary,
        s.onSecondary,
        s.secondaryContainer,
        s.onSecondaryContainer,
        s.error,
        s.onError,
        s.errorContainer,
        s.onErrorContainer,
      ];
      expect(meaning(yalda.colorScheme), meaning(classic.colorScheme));
    }
  });

  test('the Yalda skin keeps text readable', () {
    double contrast(Color a, Color b) {
      final x = a.computeLuminance() + 0.05;
      final y = b.computeLuminance() + 0.05;
      return x > y ? x / y : y / x;
    }

    for (final theme in [
      AppTheme.lightFor(AppSkin.yalda),
      AppTheme.darkFor(AppSkin.yalda),
    ]) {
      final s = theme.colorScheme;
      final pairs = <String, (Color, Color)>{
        'primary': (s.onPrimary, s.primary),
        'primary container': (s.onPrimaryContainer, s.primaryContainer),
        'tertiary': (s.onTertiary, s.tertiary),
        'tertiary container': (s.onTertiaryContainer, s.tertiaryContainer),
        'primary text on card': (s.primary, s.surfaceContainerLowest),
        'credit text on surface': (s.secondary, s.surface),
        'credit text on card': (s.secondary, s.surfaceContainerLowest),
        'debt text on surface': (s.error, s.surface),
        'debt text on card': (s.error, s.surfaceContainerLowest),
        'surface': (s.onSurface, s.surface),
        'muted text': (s.onSurfaceVariant, s.surfaceContainer),
        'banner title': (YaldaColors.onSky, YaldaColors.sky),
        'banner subtitle': (YaldaColors.onSkyMuted, YaldaColors.sky),
      };
      for (final MapEntry(:key, :value) in pairs.entries) {
        expect(
          contrast(value.$1, value.$2),
          greaterThanOrEqualTo(4.5),
          reason: '$key (${s.brightness.name})',
        );
      }
    }
  });

  test('the choice survives the end of a session', () async {
    final store = MemoryKeyValueStore();
    expect(await readSkinChoice(store), SkinChoice.auto);
    await store.write(skinChoiceKey, SkinChoice.classic.name);
    await SessionStore(store).clearSession();
    expect(await readSkinChoice(store), SkinChoice.classic);
    await store.write(skinChoiceKey, 'nowruz');
    expect(await readSkinChoice(store), SkinChoice.auto);
  });

  testWidgets('in the season the home screen greets', (tester) async {
    await pumpApp(tester, now: DateTime(2026, 12, 21));
    expect(find.byType(YaldaBanner), findsOneWidget);
    expect(
      Theme.of(tester.element(find.byType(YaldaBanner))).colorScheme.primary,
      AppTheme.lightFor(AppSkin.yalda).colorScheme.primary,
    );
  });

  testWidgets('outside the season there is no banner', (tester) async {
    await pumpApp(tester);
    expect(find.byType(YaldaBanner), findsNothing);
  });

  testWidgets('picking a skin in the profile stores it', (tester) async {
    final store = MemoryKeyValueStore();
    await pumpScreen(
      tester,
      const Scaffold(body: AppearanceTile()),
      overrides: [secureKeyValueStoreProvider.overrideWithValue(store)],
    );
    expect(find.text('خودکار'), findsOneWidget);
    await tester.tap(find.byType(AppearanceTile));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('skin-yalda')));
    await tester.pumpAndSettle();
    expect(await readSkinChoice(store), SkinChoice.yalda);
    expect(find.text('یلدا'), findsOneWidget);
  });
}
