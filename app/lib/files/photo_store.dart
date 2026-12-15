/// Shared photos that were downloaded or sent, in the app's private storage:
/// one folder per event, one file per photo. They go with the session.
library;

import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';

class PhotoStore {
  PhotoStore(this._directory);

  final Future<Directory> Function() _directory;
  int _epoch = 0;

  /// Ids come from the server: only a plain one becomes a path.
  static final _plain = RegExp(r'^[A-Za-z0-9-]{1,64}$');

  Future<Directory?> _folder(String eventId) async => _plain.hasMatch(eventId)
      ? Directory('${(await _directory()).path}/$eventId')
      : null;

  /// The photos of an event on this phone: id to path.
  Future<Map<String, String>> all(String eventId) async {
    try {
      final folder = await _folder(eventId);
      if (folder == null || !await folder.exists()) return {};
      return {
        await for (final entry in folder.list())
          if (entry is File) entry.uri.pathSegments.last: entry.path,
      };
    } catch (_) {
      return {};
    }
  }

  /// Takes the finished file [path] over and returns its new path; null when
  /// it could not be kept.
  Future<String?> keep(String eventId, String fileId, String path) async {
    final epoch = _epoch;
    try {
      final folder = await _folder(eventId);
      if (folder == null || !_plain.hasMatch(fileId)) return null;
      await folder.create(recursive: true);
      // The session ended meanwhile.
      if (epoch != _epoch) return null;
      return File(path).renameSync('${folder.path}/$fileId').path;
    } catch (_) {
      return null;
    }
  }

  Future<void> remove(String eventId, String fileId) async {
    try {
      final folder = await _folder(eventId);
      if (folder == null || !_plain.hasMatch(fileId)) return;
      await File('${folder.path}/$fileId').delete();
    } catch (_) {
      // Already gone.
    }
  }

  /// Deletes everything. Best effort: signing out never fails on it.
  Future<void> clear() async {
    _epoch++;
    try {
      final directory = await _directory();
      if (await directory.exists()) await directory.delete(recursive: true);
    } catch (_) {}
  }
}

final photoStoreProvider = Provider<PhotoStore>(
  (ref) => PhotoStore(
    () async => Directory(
      '${(await getApplicationSupportDirectory()).path}/shared_photos',
    ),
  ),
);

/// How a photo of [PhotoStore] becomes an image; tests replace it.
final photoFileImageProvider =
    Provider<ImageProvider<Object> Function(String path)>(
      (ref) =>
          (path) => FileImage(File(path)),
    );
