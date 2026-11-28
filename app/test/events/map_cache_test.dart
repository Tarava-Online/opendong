import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/config/app_config.dart';
import 'package:dongino/events/map_cache.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';

void main() {
  test('only the public OpenStreetMap server is cached', () {
    expect(cachesMapTiles(AppConfig.defaultMapTileUrl), isTrue);
    expect(cachesMapTiles('https://tiles.example.org/{z}/{x}/{y}.png'), isFalse);
    expect(
      cachesMapTiles('https://tile.openstreetmap.org.example.org/{z}/{x}/{y}'),
      isFalse,
    );
    expect(cachesMapTiles(''), isFalse);
  });

  test('clearing never throws, also without a cache directory', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    await const MapTileCache().clear();
  });

  for (final (name, end) in <(String, Future<void> Function(AuthController))>[
    ('logout', (auth) => auth.logout()),
    ('account deletion', (auth) => auth.deleteAccount(password: 'secret-pass')),
    ('an expired session', (auth) async => auth.sessionExpired()),
  ]) {
    test('$name clears the map tiles', () async {
      final cache = FakeMapTileCache();
      final adapter = FakeAdapter(
        (r) async => r.path == '/v1/me' && r.method == 'GET'
            ? jsonBody(200, meJson())
            : jsonBody(204, null),
      );
      final container = ProviderContainer.test(
        overrides: fakeBackendOverrides(
          adapter,
          kv: MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'}),
          mapCache: cache,
        ),
      );
      container.listen(authControllerProvider, (_, _) {});
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(cache.clears, 0);

      await end(container.read(authControllerProvider.notifier));

      expect(cache.clears, 1);
      expect(
        container.read(authControllerProvider).status,
        AuthStatus.signedOut,
      );
    });
  }
}
