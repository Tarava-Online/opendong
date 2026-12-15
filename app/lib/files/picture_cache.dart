/// Pictures the server names by URL (profile pictures, covers, receipts), kept
/// in the app's private cache: each is loaded once, not every time it is shown.
/// They go with the session.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:crypto/crypto.dart';
import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/painting.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';

/// Beyond [_maxBytes] the oldest go, until [_keepBytes] are left.
const int _maxBytes = 120 * 1000 * 1000;
const int _keepBytes = 90 * 1000 * 1000;

/// What [url] shows, the same for every URL of one stored picture: the URL
/// itself is signed anew with every answer. Null when that cannot be told (a
/// server before 0.11.1), and then nothing is kept.
String? pictureKey(String url) {
  final uri = Uri.tryParse(url);
  if (uri == null) return null;
  if (uri.path.contains('/v1/media/')) {
    final version = uri.queryParameters['v'] ?? '';
    return RegExp(r'^[0-9a-f]{32}$').hasMatch(version) ? version : null;
  }
  // An object store: the signature is in the query, the object in the path.
  return uri.queryParameters.keys.any((k) => k.startsWith('X-Amz-'))
      ? '${uri.host}${uri.path}'
      : null;
}

/// Loads a presigned address.
typedef FetchPicture = Future<Uint8List> Function(String url);

/// A client of its own: the request carries no API token.
FetchPicture _network(Dio dio) => (url) async {
  final answer = await dio.get<List<int>>(
    url,
    options: Options(responseType: ResponseType.bytes),
  );
  return Uint8List.fromList(answer.data ?? const []);
};

class PictureCache {
  PictureCache({
    required Future<Directory> Function() directory,
    required FetchPicture fetch,
  }) : _directory = directory,
       _fetch = fetch;

  final Future<Directory> Function() _directory;
  final FetchPicture _fetch;
  final _loading = <String, Future<Uint8List>>{};
  int _epoch = 0;
  bool _pruned = false;

  ImageProvider<Object> image(String url) {
    final key = pictureKey(url);
    return key == null ? NetworkImage(url) : KeptPicture(this, key, url);
  }

  Future<File> _file(String key) async => File(
    '${(await _directory()).path}/${sha256.convert(utf8.encode(key))}',
  );

  /// The picture from the phone, else from [url].
  Future<Uint8List> load(String key, String url) =>
      // Two sizes of one picture are one download.
      _loading[key] ??= _load(
        key,
        url,
      ).whenComplete(() => _loading.remove(key));

  Future<Uint8List> _load(String key, String url) async {
    final epoch = _epoch;
    final kept = await _read(key);
    if (kept != null) return kept;
    final bytes = await _fetch(url);
    if (bytes.isEmpty) throw const FormatException('empty picture');
    await _write(key, bytes, epoch);
    return bytes;
  }

  Future<Uint8List?> _read(String key) async {
    try {
      final bytes = await (await _file(key)).readAsBytes();
      return bytes.isEmpty ? null : bytes;
    } catch (_) {
      // Not there, or the phone has no such directory (tests).
      return null;
    }
  }

  Future<void> _write(String key, Uint8List bytes, int epoch) async {
    try {
      final file = await _file(key);
      await file.parent.create(recursive: true);
      // By rename: a half written picture is never read.
      final temporary = File('${file.path}.new');
      await temporary.writeAsBytes(bytes);
      if (epoch != _epoch) {
        // The session ended while it was loading.
        await temporary.delete();
        return;
      }
      temporary.renameSync(file.path);
      if (!_pruned) {
        _pruned = true;
        unawaited(_prune(file.parent));
      }
    } catch (_) {
      // A full disk, say: it is loaded again next time.
    }
  }

  /// Once per start is enough for pictures of this size.
  Future<void> _prune(Directory directory) async {
    try {
      final files = <(File, FileStat)>[];
      var total = 0;
      await for (final entry in directory.list()) {
        if (entry is! File) continue;
        final stat = await entry.stat();
        files.add((entry, stat));
        total += stat.size;
      }
      if (total <= _maxBytes) return;
      files.sort((a, b) => a.$2.modified.compareTo(b.$2.modified));
      for (final (file, stat) in files) {
        if (total <= _keepBytes) return;
        await file.delete();
        total -= stat.size;
      }
    } catch (_) {
      // The system clears the cache too when space is short.
    }
  }

  /// Forgets one picture that could not be drawn.
  Future<void> drop(String key) async {
    try {
      await (await _file(key)).delete();
    } catch (_) {}
  }

  /// Deletes every picture. Best effort: signing out never fails on it.
  Future<void> clear() async {
    _epoch++;
    _loading.clear();
    try {
      PaintingBinding.instance.imageCache
        ..clear()
        ..clearLiveImages();
      final directory = await _directory();
      if (await directory.exists()) await directory.delete(recursive: true);
    } catch (_) {}
  }
}

/// A picture of [PictureCache]. Equal for every URL of the same picture, so it
/// also stays in memory when the server signs a new one.
@immutable
class KeptPicture extends ImageProvider<KeptPicture> {
  const KeptPicture(this.cache, this.pictureKey, this.url);

  final PictureCache cache;
  final String pictureKey;
  final String url;

  @override
  Future<KeptPicture> obtainKey(ImageConfiguration configuration) =>
      SynchronousFuture(this);

  @override
  ImageStreamCompleter loadImage(
    KeptPicture key,
    ImageDecoderCallback decode,
  ) => MultiFrameImageStreamCompleter(codec: _codec(decode), scale: 1);

  Future<ui.Codec> _codec(ImageDecoderCallback decode) async {
    try {
      final bytes = await cache.load(pictureKey, url);
      return await decode(await ui.ImmutableBuffer.fromUint8List(bytes));
    } catch (_) {
      // Damaged on the phone, or a new URL is needed: the next try starts over.
      await cache.drop(pictureKey);
      scheduleMicrotask(
        () => PaintingBinding.instance.imageCache.evict(this),
      );
      rethrow;
    }
  }

  @override
  bool operator ==(Object other) =>
      other is KeptPicture &&
      other.pictureKey == pictureKey &&
      identical(other.cache, cache);

  @override
  int get hashCode => pictureKey.hashCode;

  /// Names no URL: it would open the picture.
  @override
  String toString() => 'KeptPicture';
}

final pictureCacheProvider = Provider<PictureCache>((ref) {
  final dio = Dio(
    BaseOptions(
      connectTimeout: const Duration(seconds: 15),
      receiveTimeout: const Duration(seconds: 30),
    ),
  );
  ref.onDispose(dio.close);
  return PictureCache(
    directory: () async =>
        Directory('${(await getApplicationCacheDirectory()).path}/pictures'),
    fetch: _network(dio),
  );
});
