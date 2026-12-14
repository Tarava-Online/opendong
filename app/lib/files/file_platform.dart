/// What the shared files need from the phone, behind providers so that tests
/// can replace it. The Android side is `SharedFiles.kt`.
library;

import 'dart:io';

import 'package:dio/dio.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';
import 'package:uuid/uuid.dart';

import '../api/api_error.dart';

/// A file chosen for upload: a copy in the app cache. An empty [path] means it
/// could not be read.
class PickedItem {
  const PickedItem({required this.path, required this.name});

  final String path;
  final String name;
}

/// Where a download is saved, always in a folder `Dongino`.
enum SaveCollection { pictures, music, downloads }

abstract interface class FilePlatform {
  /// Several photos, with their place of capture where Android gives it; the
  /// place is not even asked for without [withLocation].
  Future<List<PickedItem>> pickPhotos({required bool withLocation});

  /// Several files of any kind, byte for byte.
  Future<List<PickedItem>> pickDocuments();

  /// [path] itself, or a downscaled copy of a large photo that keeps where and
  /// when it was taken. With [removeLocation] every photo becomes a new copy
  /// without its place. Throws [PlatformException] for a broken image.
  Future<String> preparePhoto(String path, {required bool removeLocation});

  Future<int> length(String path);

  Future<Uint8List> read(String path);

  /// A path in the app cache for a download.
  Future<String> newTempPath();

  /// Deletes a copy in the app cache; anything outside it is left alone.
  Future<void> discard(String path);

  /// Asks for the storage permission where Android needs one (before 10).
  Future<bool> ensureSavePermission();

  /// Copies [path] to the phone and returns the content URI of the new item.
  Future<String> save(
    String path, {
    required String name,
    required String mimeType,
    required SaveCollection collection,
  });

  Future<bool> exists(String uri);

  /// False when no app can open it.
  Future<bool> open(String uri, String mimeType);
}

class AndroidFilePlatform implements FilePlatform {
  const AndroidFilePlatform();

  static const MethodChannel channel = MethodChannel('dongino/shared_files');

  @override
  Future<List<PickedItem>> pickPhotos({required bool withLocation}) async {
    final picked = await channel.invokeListMethod<Object?>('pickPhotos', {
      'withLocation': withLocation,
    });
    return [
      for (final item in picked ?? const <Object?>[])
        if (item case {'path': final String path, 'name': final String name})
          PickedItem(path: path, name: name),
    ];
  }

  @override
  Future<List<PickedItem>> pickDocuments() async {
    final picked = <PickedItem>[];
    for (final file in await FilePicker.pickFiles()) {
      var path = file.path;
      if (path == null) {
        path = await newTempPath();
        final sink = File(path).openWrite();
        try {
          await sink.addStream(file.readAsByteStream());
        } finally {
          await sink.close();
        }
      }
      picked.add(PickedItem(path: path, name: file.name));
    }
    return picked;
  }

  @override
  Future<String> preparePhoto(
    String path, {
    required bool removeLocation,
  }) async => (await channel.invokeMethod<String>('preparePhoto', {
    'path': path,
    'removeLocation': removeLocation,
  }))!;

  @override
  Future<int> length(String path) => File(path).length();

  @override
  Future<Uint8List> read(String path) => File(path).readAsBytes();

  @override
  Future<String> newTempPath() async {
    final cache = await getTemporaryDirectory();
    final folder = Directory('${cache.path}/shared_files');
    await folder.create(recursive: true);
    return '${folder.path}/${const Uuid().v4()}';
  }

  @override
  Future<void> discard(String path) async {
    if (path.isEmpty) return;
    try {
      final cache = await getTemporaryDirectory();
      if (!path.startsWith('${cache.path}/') || path.contains('/../')) return;
      await File(path).delete();
    } on FileSystemException {
      // Already gone; the system clears the cache eventually.
    } on MissingPluginException {
      // No native side.
    }
  }

  @override
  Future<bool> ensureSavePermission() async =>
      await channel.invokeMethod<bool>('ensureSavePermission') ?? false;

  @override
  Future<String> save(
    String path, {
    required String name,
    required String mimeType,
    required SaveCollection collection,
  }) async => (await channel.invokeMethod<String>('save', {
    'path': path,
    'name': name,
    'mimeType': mimeType,
    'collection': collection.name,
  }))!;

  @override
  Future<bool> exists(String uri) async =>
      await channel.invokeMethod<bool>('exists', {'uri': uri}) ?? false;

  @override
  Future<bool> open(String uri, String mimeType) async =>
      await channel.invokeMethod<bool>('open', {
        'uri': uri,
        'mimeType': mimeType,
      }) ??
      false;
}

final filePlatformProvider = Provider<FilePlatform>(
  (ref) => const AndroidFilePlatform(),
);

/// Fetches a presigned address into [path].
typedef FetchToFile =
    Future<void> Function(
      String url,
      String path, {
      required void Function(int received, int total) onProgress,
      required CancelToken cancel,
    });

/// A client of its own: the storage host never sees the API token. The address
/// is not logged and not part of the error.
final fetchToFileProvider = Provider<FetchToFile>((ref) {
  final dio = Dio(
    BaseOptions(
      connectTimeout: const Duration(seconds: 15),
      receiveTimeout: const Duration(seconds: 60),
    ),
  );
  ref.onDispose(dio.close);
  return (url, path, {required onProgress, required cancel}) async {
    try {
      await dio.download(
        url,
        path,
        onReceiveProgress: onProgress,
        cancelToken: cancel,
      );
    } on DioException {
      throw const ApiException(ApiErrorCode.network);
    }
  };
});

/// How the upload queue waits before it tries again.
final uploadDelayProvider = Provider<Future<void> Function(Duration)>(
  (ref) => Future<void>.delayed,
);
