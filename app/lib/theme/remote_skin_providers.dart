/// Fetches the server's skin and keeps it on the phone, so the next start
/// wears it before the first frame and it also works offline.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:crypto/crypto.dart';
import 'package:dio/dio.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';

import '../config/app_config.dart';
import 'remote_skin.dart';
import 'skin_providers.dart';

const int _maxImageBytes = 512 * 1024;
const int _maxImageSide = 1024;
const int _maxJsonBytes = 64 * 1024;

/// How long a fetch is good for before coming back to the app asks again.
const Duration skinRefreshAfter = Duration(hours: 6);

/// GET that gives up once more than [limit] bytes arrived, so a wrong answer
/// is never collected in memory whole.
Future<Response<T>> _getAtMost<T>(
  Dio dio,
  String path,
  int limit, {
  Options? options,
}) {
  final cancel = CancelToken();
  return dio.get<T>(
    path,
    options: options,
    cancelToken: cancel,
    onReceiveProgress: (received, _) {
      if (received > limit) cancel.cancel();
    },
  );
}

/// The stored skin: `skin.json` and its picture in one directory.
class SkinCache {
  SkinCache(this._directory);

  final Future<Directory> Function() _directory;

  Future<File> _file(String name) async =>
      File('${(await _directory()).path}/$name');

  /// The stored skin, checked again; null when there is none. Never throws:
  /// the app must start either way.
  Future<RemoteSkin?> read() async {
    try {
      final json = await _file('skin.json');
      if (!await json.exists()) return null;
      var skin = RemoteSkin.tryParse(jsonDecode(await json.readAsString()));
      if (skin == null) return null;
      final sha = skin.imageSha256;
      if (sha != null) {
        final bytes = await (await _file('skin-banner')).readAsBytes();
        if (sha256.convert(bytes).toString() != sha) return null;
        skin = skin.withImage(bytes);
      }
      // Without its cover the skin is still worn.
      final coverSha = skin.coverSha256;
      final cover = await _file('skin-cover');
      if (coverSha != null && await cover.exists()) {
        final bytes = await cover.readAsBytes();
        if (sha256.convert(bytes).toString() == coverSha) {
          skin = skin.withCover(bytes);
        }
      }
      return skin;
    } on Exception {
      return null;
    }
  }

  Future<void> write(
    Map<String, Object?> json,
    Uint8List? image, [
    Uint8List? cover,
  ]) async {
    final directory = await _directory();
    await directory.create(recursive: true);
    if (image != null) {
      await (await _file('skin-banner')).writeAsBytes(image, flush: true);
    }
    if (cover != null) {
      await (await _file('skin-cover')).writeAsBytes(cover, flush: true);
    }
    // Last and by rename: a half written skin is never read.
    final temporary = await _file('skin.json.new');
    await temporary.writeAsString(jsonEncode(json), flush: true);
    await temporary.rename((await _file('skin.json')).path);
  }

  Future<void> clear() async {
    for (final name in ['skin.json', 'skin-banner', 'skin-cover']) {
      final file = await _file(name);
      if (await file.exists()) await file.delete();
    }
  }
}

SkinCache deviceSkinCache() => SkinCache(
  () async =>
      Directory('${(await getApplicationSupportDirectory()).path}/skin'),
);

/// A small picture only: its size is read before anything decodes it.
Future<bool> isUsableSkinImage(Uint8List bytes) async {
  if (bytes.length > _maxImageBytes) return false;
  try {
    final buffer = await ui.ImmutableBuffer.fromUint8List(bytes);
    final descriptor = await ui.ImageDescriptor.encoded(buffer);
    final fits =
        descriptor.width <= _maxImageSide && descriptor.height <= _maxImageSide;
    descriptor.dispose();
    buffer.dispose();
    return fits;
  } on Exception {
    return false;
  }
}

final skinCacheProvider = Provider<SkinCache>((ref) => deviceSkinCache());

/// No session and no token: the request says nothing about the user. Null in a
/// build without a server address.
final skinDioProvider = Provider<Dio?>((ref) {
  if (AppConfig.apiBaseUrl.isEmpty) return null;
  final dio = Dio(
    BaseOptions(
      baseUrl: AppConfig.apiBaseUrl,
      connectTimeout: const Duration(seconds: 10),
      receiveTimeout: const Duration(seconds: 20),
    ),
  );
  ref.onDispose(dio.close);
  return dio;
});

/// The cached skin read before the first frame (see main.dart).
final initialRemoteSkinProvider = Provider<RemoteSkin?>((ref) => null);

final remoteSkinProvider = NotifierProvider<RemoteSkinController, RemoteSkin?>(
  RemoteSkinController.new,
);

class RemoteSkinController extends Notifier<RemoteSkin?> {
  DateTime? _fetched;
  bool _busy = false;

  @override
  RemoteSkin? build() {
    final listener = AppLifecycleListener(
      onResume: () {
        final last = _fetched;
        final now = ref.read(skinClockProvider)();
        if (last == null || now.difference(last) >= skinRefreshAfter) {
          unawaited(refresh());
        }
      },
    );
    ref.onDispose(listener.dispose);
    unawaited(Future.microtask(refresh));
    return ref.watch(initialRemoteSkinProvider);
  }

  /// Null for one that is not what its hash says, or too large.
  Future<Uint8List?> _picture(Dio dio, String path, String sha) async {
    final got = await _getAtMost<List<int>>(
      dio,
      path,
      _maxImageBytes,
      options: Options(responseType: ResponseType.bytes),
    );
    final bytes = Uint8List.fromList(got.data ?? const []);
    return sha256.convert(bytes).toString() == sha &&
            await isUsableSkinImage(bytes)
        ? bytes
        : null;
  }

  /// Asks the server. Anything but a clear answer (no network, a server that
  /// does not know this endpoint, a login page of a hotel) keeps what is there.
  Future<void> refresh() async {
    if (_busy || !ref.mounted) return;
    final dio = ref.read(skinDioProvider);
    if (dio == null) return;
    _busy = true;
    try {
      final answer = await _getAtMost<Object?>(
        dio,
        '/v1/skin',
        _maxJsonBytes,
      );
      final body = answer.data;
      if (body is! Map<String, Object?> || !body.containsKey('skin')) return;
      final cache = ref.read(skinCacheProvider);
      var skin = RemoteSkin.tryParse(body['skin']);
      Uint8List? image;
      final sha = skin?.imageSha256;
      // The picture already worn is not downloaded again.
      final worn = state;
      if (sha != null && worn?.imageSha256 == sha && worn?.image != null) {
        image = worn!.image;
        skin = skin!.withImage(image!);
      } else if (sha != null) {
        image = await _picture(dio, '/v1/skin/banner/$sha', sha);
        if (image == null) return;
        skin = skin!.withImage(image);
      }
      final coverSha = skin?.coverSha256;
      Uint8List? cover;
      if (coverSha != null) {
        cover = worn?.coverSha256 == coverSha ? worn?.cover : null;
        try {
          cover ??= await _picture(dio, '/v1/skin/cover/$coverSha', coverSha);
        } on DioException {
          // The skin is worn without it; the next refresh asks again.
        }
        if (cover != null) skin = skin!.withCover(cover);
      }
      if (skin == null) {
        await cache.clear();
      } else {
        await cache.write(
          body['skin']! as Map<String, Object?>,
          image,
          cover,
        );
      }
      if (!ref.mounted) return;
      // A cover that did not arrive is asked for at the next chance.
      if (coverSha == null || cover != null) {
        _fetched = ref.read(skinClockProvider)();
      }
      state = skin;
    } on DioException {
      // Keep what is there.
    } on Exception {
      // A full disk, say: keep what is there.
    } finally {
      _busy = false;
    }
  }
}
