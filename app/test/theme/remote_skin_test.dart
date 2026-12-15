import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/theme/app_colors.dart';
import 'package:dongino/theme/app_skin.dart';
import 'package:dongino/theme/remote_skin.dart';
import 'package:dongino/theme/remote_skin_providers.dart';
import 'package:dongino/theme/skin_widgets.dart';
import 'package:dongino/theme/yalda_art.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/profile.dart' show tinyPng;
import '../helpers/test_app.dart';

/// The example the server ships (deploy/skin.example.json): 25 December 2026
/// to 2 January 2027.
const String _example = '''
{
  "id": "christmas-2026",
  "from": "2026-12-25",
  "to": "2027-01-02",
  "light": {
    "primary": "#4B1D52",
    "onPrimary": "#FFFFFF",
    "primaryContainer": "#65316C",
    "onPrimaryContainer": "#FFFFFF",
    "tertiary": "#5A4300",
    "onTertiary": "#FFFFFF",
    "tertiaryContainer": "#6E5300",
    "onTertiaryContainer": "#FFE9B8",
    "surface": "#FFF7F9",
    "surfaceDim": "#E5D6DC",
    "surfaceBright": "#FFF7F9",
    "surfaceContainerLowest": "#FFFFFF",
    "surfaceContainerLow": "#FCEFF3",
    "surfaceContainer": "#F7E8EE",
    "surfaceContainerHigh": "#F2E2E9",
    "surfaceContainerHighest": "#ECDCE3",
    "onSurface": "#201A1E",
    "onSurfaceVariant": "#514349",
    "outline": "#83727A",
    "outlineVariant": "#D6C1CA",
    "inverseSurface": "#362E32",
    "onInverseSurface": "#FBEDF2",
    "inversePrimary": "#F1B0F2"
  },
  "dark": {
    "primary": "#F2C46D",
    "onPrimary": "#3F2D00",
    "primaryContainer": "#5B2C63",
    "onPrimaryContainer": "#FFE3FA",
    "tertiary": "#F0B3C4",
    "onTertiary": "#4A1F2E",
    "tertiaryContainer": "#65354A",
    "onTertiaryContainer": "#FFD9E3",
    "surface": "#141026",
    "surfaceDim": "#141026",
    "surfaceBright": "#3B3552",
    "surfaceContainerLowest": "#0F0B1F",
    "surfaceContainerLow": "#1C1730",
    "surfaceContainer": "#211C36",
    "surfaceContainerHigh": "#2C2642",
    "surfaceContainerHighest": "#37314E",
    "onSurface": "#E8E0F2",
    "onSurfaceVariant": "#CBC3DA",
    "outline": "#958DA5",
    "outlineVariant": "#494357",
    "inverseSurface": "#E8E0F2",
    "onInverseSurface": "#322D40",
    "inversePrimary": "#7A5900"
  },
  "banner": {
    "background": "#14382A",
    "text": "#FFFFFF",
    "title": {
      "fa": "کریسمس مبارک",
      "en": "Merry Christmas"
    },
    "subtitle": {
      "fa": "روزهای خوبی دور هم داشته باشید",
      "en": "Good days together"
    },
    "image": null
  }
}
''';

Map<String, Object?> exampleSkin() => jsonDecode(_example) as Map<String, Object?>;

void main() {
  setUpAll(loadAppFonts);

  test('the server example is worn on its days', () {
    final skin = RemoteSkin.tryParse(exampleSkin())!;
    final christmas = DateTime(2026, 12, 25);
    expect(skin.isOn(DateTime(2026, 12, 24, 23, 59)), isFalse);
    expect(skin.isOn(christmas), isTrue);
    expect(skin.isOn(DateTime(2027, 1, 2, 23, 59)), isTrue);
    expect(skin.isOn(DateTime(2027, 1, 3)), isFalse);
    expect(resolveSkin(SkinChoice.auto, christmas, skin), AppSkin.seasonal);
    expect(resolveSkin(SkinChoice.classic, christmas, skin), AppSkin.classic);
    expect(skin.light.secondary, AppColors.light.secondary);
    expect(skin.dark.error, AppColors.dark.error);
  });

  test('a skin that breaks a rule is refused as a whole', () {
    final changes = <void Function(Map<String, Object?>)>[
      (s) => s['to'] = '2027-06-01',
      (s) => s['to'] = '2026-12-01',
      (s) => (s['light']! as Map).remove('primary'),
      (s) => (s['light']! as Map)['onSurface'] = '#FFF7F9',
      (s) => (s['banner']! as Map)['text'] = '#14382A',
      (s) => (s['banner']! as Map)['image'] = '../x',
      (s) => s.remove('banner'),
    ];
    for (final change in changes) {
      final json = exampleSkin();
      change(json);
      expect(RemoteSkin.tryParse(json), isNull);
    }
    expect(RemoteSkin.tryParse(null), isNull);
    expect(RemoteSkin.tryParse('skin'), isNull);
  });

  group('fetching', () {
    late Directory directory;
    setUp(() => directory = Directory.systemTemp.createTempSync('skin'));
    tearDown(() => directory.deleteSync(recursive: true));

    Future<RemoteSkin?> fetch(
      FakeAdapter adapter, {
      required SkinCache cache,
    }) async {
      final container = ProviderContainer(
        overrides: [
          skinCacheProvider.overrideWithValue(cache),
          skinDioProvider.overrideWithValue(fakeDio(adapter)),
          initialRemoteSkinProvider.overrideWithValue(await cache.read()),
        ],
      );
      addTearDown(container.dispose);
      await container.read(remoteSkinProvider.notifier).refresh();
      // The fetch the controller starts by itself may be the one running.
      await Future<void>.delayed(const Duration(milliseconds: 200));
      return container.read(remoteSkinProvider);
    }

    testWidgets('keeps the answer, survives errors, drops on null', (
      tester,
    ) async {
      await tester.runAsync(() async {
        final cache = SkinCache(() async => directory);
        final offered = await fetch(
          FakeAdapter((r) => jsonBody(200, {'skin': exampleSkin()})),
          cache: cache,
        );
        expect(offered?.id, 'christmas-2026');
        // An older server, then a broken one: the stored skin stays.
        for (final status in [404, 500]) {
          final kept = await fetch(
            FakeAdapter((r) => errorBody(status, 'x')),
            cache: cache,
          );
          expect(kept?.id, 'christmas-2026', reason: '$status');
        }
        // An endless or huge answer is dropped on the way.
        final huge = exampleSkin()..['padding'] = 'x' * 100000;
        final still = await fetch(
          FakeAdapter((r) => jsonBody(200, {'skin': huge, 'n': 1})),
          cache: cache,
        );
        expect(still?.id, 'christmas-2026');
        expect(
          File('${directory.path}/skin.json').lengthSync(),
          lessThan(10000),
        );
        final none = await fetch(
          FakeAdapter((r) => jsonBody(200, {'skin': null})),
          cache: cache,
        );
        expect(none, isNull);
        expect(await cache.read(), isNull);
      });
    });
  });

  testWidgets('a default cover is kept; without it the skin is still worn', (
    tester,
  ) async {
    await tester.runAsync(() async {
      final directory = Directory.systemTemp.createTempSync('skin');
      addTearDown(() => directory.deleteSync(recursive: true));
      final sha = sha256.convert(tinyPng).toString();
      final json = exampleSkin()..['cover'] = sha;
      final cache = SkinCache(() async => directory);
      await cache.write(json, null, tinyPng);
      expect((await cache.read())?.cover, tinyPng);

      File('${directory.path}/skin-cover').writeAsBytesSync([1]);
      final worn = await cache.read();
      expect(worn?.id, 'christmas-2026');
      expect(worn?.cover, isNull);
      expect(
        RemoteSkin.tryParse(exampleSkin()..['cover'] = '../x'),
        isNull,
      );
    });
  });

  testWidgets('the Yalda cover is a picture the server takes', (tester) async {
    await tester.runAsync(() async {
      final bytes = await drawYaldaCover();
      expect(await isUsableSkinImage(bytes), isTrue);
    });
  });

  testWidgets('the banner shows the server greeting', (tester) async {
    final skin = RemoteSkin.tryParse(exampleSkin())!;
    await pumpApp(
      tester,
      now: DateTime(2026, 12, 26),
      overrides: [
        ...fakeBackendOverrides(FakeAdapter((r) => errorBody(500, 'x'))),
        initialRemoteSkinProvider.overrideWithValue(skin),
        skinDioProvider.overrideWithValue(null),
        authControllerProvider.overrideWith(SignedInAuthController.new),
      ],
    );
    expect(find.byType(SkinBanner), findsOneWidget);
    expect(find.text('کریسمس مبارک'), findsOneWidget);
  });
}
