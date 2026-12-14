import 'dart:convert';
import 'dart:io';

import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/theme/app_colors.dart';
import 'package:dongino/theme/app_skin.dart';
import 'package:dongino/theme/remote_skin.dart';
import 'package:dongino/theme/remote_skin_providers.dart';
import 'package:dongino/theme/skin_providers.dart';
import 'package:dongino/theme/skin_widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

/// The example the server ships: 25 December 2026 to 2 January 2027.
Map<String, Object?> exampleSkin() =>
    jsonDecode(File('../deploy/skin.example.json').readAsStringSync())
        as Map<String, Object?>;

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
        final none = await fetch(
          FakeAdapter((r) => jsonBody(200, {'skin': null})),
          cache: cache,
        );
        expect(none, isNull);
        expect(await cache.read(), isNull);
      });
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
