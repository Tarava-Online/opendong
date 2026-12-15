import 'dart:async';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/files/file_platform.dart';
import 'package:dongino/files/photo_store.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart' show MemoryImage;
import 'package:flutter_riverpod/misc.dart' show Override;

import 'profile.dart' show tinyPng;

Map<String, Object?> fileJson({
  String id = 'f1',
  String kind = 'file',
  String name = 'برنامه.pdf',
  String type = 'application/pdf',
  int size = 2048,
  String? sender = 'علی',
  String? preview,
  bool canDelete = false,
}) => {
  'id': id,
  'kind': kind,
  'name': name,
  'content_type': type,
  'byte_size': size,
  'uploaded_by_person_id': 'p1',
  'uploaded_by_display_name': sender,
  'created_at': '2026-11-25T08:00:00Z',
  'preview': preview,
  'can_delete': canDelete,
};

Map<String, Object?> fileListJson(
  List<Map<String, Object?>> files, {
  bool canUpload = true,
  int used = 2048,
  Object? uploadBlock,
  // Null = an older server, which does not send the field.
  bool? giftOnly,
}) => {
  'can_upload': canUpload,
  'upload_block': uploadBlock,
  'gift_only': ?giftOnly,
  'used_bytes': used,
  'quota_bytes': 209715200,
  'files': files,
};

/// The phone, in memory.
class FakeFilePlatform implements FilePlatform {
  List<PickedItem> photos = [];
  List<PickedItem> documents = [];

  /// Sizes by path; 10 bytes otherwise.
  final sizes = <String, int>{};

  /// Paths that are not an image the phone can read.
  final broken = <String>{};

  /// Saved items that are still on the phone.
  final onPhone = <String>{};

  final prepared = <String>[];

  /// Paths that had to lose their place.
  final locationRemoved = <String>[];

  /// What the last choice of photos asked for.
  bool? askedLocation;
  final discarded = <String>[];
  final saved = <(String name, String mimeType, SaveCollection collection)>[];
  final opened = <String>[];

  bool permission = true;
  bool canOpen = true;
  int _temp = 0;

  @override
  Future<List<PickedItem>> pickPhotos({required bool withLocation}) async {
    askedLocation = withLocation;
    return photos;
  }

  @override
  Future<List<PickedItem>> pickDocuments() async => documents;

  @override
  Future<String> preparePhoto(
    String path, {
    required bool removeLocation,
  }) async {
    prepared.add(path);
    if (removeLocation) locationRemoved.add(path);
    if (broken.contains(path)) {
      throw PlatformException(code: 'unsupported_image');
    }
    return path;
  }

  @override
  Future<int> length(String path) async => sizes[path] ?? 10;

  @override
  Future<Uint8List> read(String path) async => Uint8List(10);

  @override
  Future<String> newTempPath() async => '/cache/${_temp++}';

  @override
  Future<void> discard(String path) async => discarded.add(path);

  @override
  Future<bool> ensureSavePermission() async => permission;

  @override
  Future<String> save(
    String path, {
    required String name,
    required String mimeType,
    required SaveCollection collection,
  }) async {
    saved.add((name, mimeType, collection));
    final uri = 'content://media/${saved.length}';
    onPhone.add(uri);
    return uri;
  }

  @override
  Future<bool> exists(String uri) async => onPhone.contains(uri);

  @override
  Future<bool> open(String uri, String mimeType) async {
    opened.add(uri);
    return canOpen;
  }
}

/// The photos inside the app, in memory.
class FakePhotoStore implements PhotoStore {
  /// `event/file`.
  final kept = <String>{};
  final sources = <String>[];
  int clears = 0;
  bool full = false;

  @override
  Future<Map<String, String>> all(String eventId) async => {
    for (final key in kept)
      if (key.startsWith('$eventId/')) key.split('/').last: '/photos/$key',
  };

  @override
  Future<String?> keep(String eventId, String fileId, String path) async {
    if (full) return null;
    sources.add(path);
    kept.add('$eventId/$fileId');
    return '/photos/$eventId/$fileId';
  }

  @override
  Future<void> remove(String eventId, String fileId) async =>
      kept.remove('$eventId/$fileId');

  @override
  Future<void> clear() async {
    clears++;
    kept.clear();
  }
}

/// The storage host and the clock of the upload queue.
class FakeTransfers {
  final platform = FakeFilePlatform();
  final photos = FakePhotoStore();

  final fetched = <String>[];

  /// While set, a download waits for it.
  Completer<void>? hold;
  bool failFetch = false;

  final waits = <Duration>[];

  List<Override> get overrides => [
    filePlatformProvider.overrideWithValue(platform),
    photoStoreProvider.overrideWithValue(photos),
    photoFileImageProvider.overrideWithValue((_) => MemoryImage(tinyPng)),
    fetchToFileProvider.overrideWithValue((
      url,
      path, {
      required onProgress,
      required CancelToken cancel,
    }) async {
      fetched.add(url);
      onProgress(1, 2);
      final wait = hold;
      if (wait != null) {
        await Future.any<void>([wait.future, cancel.whenCancel]);
      }
      if (failFetch || cancel.isCancelled) {
        throw const ApiException(ApiErrorCode.network);
      }
    }),
    uploadDelayProvider.overrideWithValue(
      (duration) async => waits.add(duration),
    ),
  ];
}
