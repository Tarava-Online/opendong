/// The disk cache of map tiles. The public OpenStreetMap server requires clients to cache
/// (https://operations.osmfoundation.org/policies/tiles/); the tiles show which places
/// were looked at, so they stay in the app's private cache and go with the session.
library;

import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';

const String _publicOsmTileHost = 'tile.openstreetmap.org';

/// Far below the library's 1 GB default; enough for the places a group visits.
const int _maxCacheBytes = 50 * 1000 * 1000;

/// Whether tiles from [tileUrl] are kept on disk: only for the public OpenStreetMap
/// server.
bool cachesMapTiles(String tileUrl) =>
    Uri.tryParse(tileUrl)?.host == _publicOsmTileHost;

class MapTileCache {
  const MapTileCache();

  MapCachingProvider providerFor(String tileUrl) => cachesMapTiles(tileUrl)
      // Freshness follows the server's HTTP headers (7 days without them).
      ? _disk()
      : const DisabledMapCachingProvider();

  /// Deletes every cached tile. Best effort: signing out never fails on it.
  Future<void> clear() async {
    try {
      // Fails here, catchably, where the platform has no cache directory; the
      // library would otherwise fail in the background and never answer.
      await getApplicationCacheDirectory();
      await _disk().destroy(deleteCache: true);
    } catch (_) {}
  }

  BuiltInMapCachingProvider _disk() =>
      BuiltInMapCachingProvider.getOrCreateInstance(
        maxCacheSize: _maxCacheBytes,
      );
}

final mapTileCacheProvider = Provider<MapTileCache>(
  (ref) => const MapTileCache(),
);
