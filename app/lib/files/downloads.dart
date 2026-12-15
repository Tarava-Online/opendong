/// Downloads, one per tap and never by themselves. App-wide, so that leaving
/// the screen does not stop one. A photo stays inside the app, other files go
/// to the phone's folders.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../api/file_models.dart';
import '../auth/auth_providers.dart';
import 'file_name.dart';
import 'file_platform.dart';
import 'files_providers.dart';
import 'photo_store.dart';
import 'saved_files.dart';

/// A download that runs, or one that failed and can be retried.
class Download {
  const Download({this.progress = 0, this.error, this.failed = false});

  /// 0 to 1.
  final double progress;

  /// Null for a failure on the phone itself (saving).
  final ApiException? error;
  final bool failed;
}

class DownloadsState {
  const DownloadsState({
    this.active = const {},
    this.saved = const {},
    this.photos = const {},
    this.batchEventId,
  });

  /// By file id.
  final Map<String, Download> active;

  /// Ids of files that are on the phone, photos excepted.
  final Set<String> saved;

  /// Photos kept in the app: file id to path.
  final Map<String, String> photos;

  /// The event whose photos are being downloaded all.
  final String? batchEventId;

  DownloadsState copyWith({
    Map<String, Download>? active,
    Set<String>? saved,
    Map<String, String>? photos,
  }) => DownloadsState(
    active: active ?? this.active,
    saved: saved ?? this.saved,
    photos: photos ?? this.photos,
    batchEventId: batchEventId,
  );

  DownloadsState withBatch(String? eventId) => DownloadsState(
    active: active,
    saved: saved,
    photos: photos,
    batchEventId: eventId,
  );
}

/// What a tap on a file came to.
enum TapOutcome {
  /// Nothing to say.
  done,
  openFailed,

  /// It was saved once and has been deleted since: it is offered again.
  goneFromPhone,
  permissionDenied,
  saved,
}

final downloadsProvider = NotifierProvider<DownloadsController, DownloadsState>(
  DownloadsController.new,
);

class DownloadsController extends Notifier<DownloadsState> {
  final _tokens = <String, CancelToken>{};
  final _busy = <String>{};

  /// What [fetchAllPhotos] is loading now.
  final _batch = <String>{};

  /// Photos sent from here that no list of the server has shown yet.
  final _unlisted = <String>{};
  int _generation = 0;
  String? _userId;

  @override
  DownloadsState build() {
    // Another account starts from nothing.
    _userId = ref.watch(authControllerProvider.select((auth) => auth.user?.id));
    ref.onDispose(() {
      _generation++;
      for (final token in _tokens.values) {
        token.cancel();
      }
      _tokens.clear();
      _busy.clear();
      _batch.clear();
      _unlisted.clear();
    });
    return const DownloadsState();
  }

  bool _isCurrent(int generation) => ref.mounted && generation == _generation;

  void _set(String fileId, Download? download) {
    final active = {...state.active};
    if (download == null) {
      active.remove(fileId);
    } else {
      active[fileId] = download;
    }
    state = state.copyWith(active: active);
  }

  void _mark(String fileId, {required bool saved}) {
    if (state.saved.contains(fileId) == saved) return;
    state = state.copyWith(
      saved: saved
          ? {...state.saved, fileId}
          : state.saved.difference({fileId}),
    );
  }

  void _keepPhoto(String fileId, String? path) {
    final photos = {...state.photos};
    if (path == null) {
      photos.remove(fileId);
    } else {
      photos[fileId] = path;
    }
    state = state.copyWith(photos: photos);
  }

  /// Looks which of [files] are still on the phone. Downloads nothing. With
  /// [complete] they are all files of the event: photos that were deleted from
  /// it leave this phone too.
  Future<void> check(
    String eventId,
    List<EventFile> files, {
    required bool complete,
  }) async {
    final userId = _userId;
    if (userId == null) return;
    final generation = _generation;
    final ids = [
      for (final f in files)
        if (f.kind != FileKind.photo) f.id,
    ];
    final store = ref.read(photoStoreProvider);
    final kept = await store.all(eventId);
    if (!_isCurrent(generation)) return;
    final listed = {for (final f in files) f.id};
    state = state.copyWith(
      photos: {
        ...state.photos,
        for (final MapEntry(:key, :value) in kept.entries)
          if (listed.contains(key)) key: value,
      },
    );
    _unlisted.removeAll(listed);
    if (complete) {
      for (final id in kept.keys) {
        if (listed.contains(id) || _unlisted.contains(id)) continue;
        _keepPhoto(id, null);
        await store.remove(eventId, id);
        if (!_isCurrent(generation)) return;
      }
      if (!_isCurrent(generation)) return;
    }
    final platform = ref.read(filePlatformProvider);
    final known = await ref.read(savedFilesStoreProvider).all(userId);
    for (final id in ids) {
      final uri = known[id];
      var there = false;
      if (uri != null) {
        try {
          there = await platform.exists(uri);
        } on Exception {
          continue;
        }
      }
      if (!_isCurrent(generation)) return;
      _mark(id, saved: there);
    }
  }

  /// Downloads one photo into the app. Nothing happens when it is there.
  Future<void> fetchPhoto(String groupId, String eventId, EventFile file) async {
    final userId = _userId;
    if (userId == null || state.photos.containsKey(file.id)) return;
    if (!_busy.add(file.id)) return;
    final generation = _generation;
    try {
      await _download(userId, groupId, eventId, file, generation);
    } on Exception {
      if (_isCurrent(generation)) {
        _set(file.id, const Download(failed: true));
      }
    } finally {
      if (generation == _generation) _busy.remove(file.id);
    }
  }

  /// Downloads every photo of [files] that is not on the phone, two at a time.
  Future<void> fetchAllPhotos(
    String groupId,
    String eventId,
    List<EventFile> files,
  ) async {
    if (state.batchEventId != null) return;
    final generation = _generation;
    final waiting = [
      for (final f in files)
        if (f.kind == FileKind.photo && !state.photos.containsKey(f.id)) f,
    ].iterator;
    state = state.withBatch(eventId);
    Future<void> work() async {
      while (_isCurrent(generation) &&
          state.batchEventId != null &&
          waiting.moveNext()) {
        final file = waiting.current;
        _batch.add(file.id);
        await fetchPhoto(groupId, eventId, file);
        _batch.remove(file.id);
        if (!_isCurrent(generation)) return;
        // One damaged photo does not stop the rest; no connection, no room on
        // the phone or a limit does.
        final failed = state.active[file.id];
        if (failed != null &&
            failed.failed &&
            failed.error?.code != ApiErrorCode.notFound) {
          state = state.withBatch(null);
        }
      }
    }

    await Future.wait([work(), work()]);
    if (_isCurrent(generation)) state = state.withBatch(null);
  }

  void stopAllPhotos() {
    state = state.withBatch(null);
    _batch.toList().forEach(cancel);
  }

  /// Takes over the copy of a photo this phone has just sent.
  Future<void> adoptPhoto(String eventId, EventFile file, String path) async {
    if (file.kind != FileKind.photo) return;
    final generation = _generation;
    _unlisted.add(file.id);
    final kept = await ref
        .read(photoStoreProvider)
        .keep(eventId, file.id, path);
    if (kept != null && _isCurrent(generation)) _keepPhoto(file.id, kept);
  }

  /// A photo that was deleted, or that cannot be drawn.
  Future<void> forgetPhoto(String eventId, String fileId) async {
    cancel(fileId);
    _keepPhoto(fileId, null);
    await ref.read(photoStoreProvider).remove(eventId, fileId);
  }

  /// Copies a photo of the app to the phone's gallery, once.
  Future<TapOutcome> savePhoto(EventFile file) async {
    final userId = _userId;
    final path = state.photos[file.id];
    if (userId == null || path == null) return TapOutcome.openFailed;
    final platform = ref.read(filePlatformProvider);
    final store = ref.read(savedFilesStoreProvider);
    try {
      if (!await platform.ensureSavePermission()) {
        return TapOutcome.permissionDenied;
      }
      final uri = (await store.all(userId))[file.id];
      if (uri != null && await platform.exists(uri)) return TapOutcome.saved;
      await store.put(
        userId,
        file.id,
        await platform.save(
          path,
          name: safeFileName(file.name, file.contentType),
          mimeType: file.contentType,
          collection: SaveCollection.pictures,
        ),
      );
      return TapOutcome.saved;
    } on Exception {
      return TapOutcome.openFailed;
    }
  }

  /// Opens the saved item, or downloads this one file when there is none.
  Future<TapOutcome> tap(String groupId, String eventId, EventFile file) async {
    final userId = _userId;
    if (userId == null || !_busy.add(file.id)) return TapOutcome.done;
    final generation = _generation;
    try {
      final platform = ref.read(filePlatformProvider);
      final store = ref.read(savedFilesStoreProvider);
      if (!await platform.ensureSavePermission()) {
        return TapOutcome.permissionDenied;
      }
      final uri = (await store.all(userId))[file.id];
      if (uri != null) {
        if (await platform.exists(uri)) {
          if (_isCurrent(generation)) {
            _mark(file.id, saved: true);
            _set(file.id, null);
          }
          return await platform.open(uri, file.contentType)
              ? TapOutcome.done
              : TapOutcome.openFailed;
        }
        await store.remove(userId, file.id);
        // The row said "saved": ask before fetching it again.
        if (_isCurrent(generation) && state.saved.contains(file.id)) {
          _mark(file.id, saved: false);
          return TapOutcome.goneFromPhone;
        }
      }
      if (!_isCurrent(generation)) return TapOutcome.done;
      return await _download(userId, groupId, eventId, file, generation);
    } on Exception {
      if (_isCurrent(generation)) {
        _set(file.id, const Download(failed: true));
      }
      return TapOutcome.done;
    } finally {
      if (generation == _generation) _busy.remove(file.id);
    }
  }

  Future<TapOutcome> _download(
    String userId,
    String groupId,
    String eventId,
    EventFile file,
    int generation,
  ) async {
    final platform = ref.read(filePlatformProvider);
    final store = ref.read(savedFilesStoreProvider);
    final fetch = ref.read(fetchToFileProvider);
    final api = ref.read(filesApiProvider);
    // A type the contract does not name is never written to the phone.
    if (!kSharedFileExtensions.containsKey(file.contentType)) {
      _set(file.id, const Download(failed: true));
      return TapOutcome.done;
    }
    final token = _tokens[file.id] = CancelToken();
    _set(file.id, const Download());
    String? path;
    try {
      final link = await api.download(
        groupId,
        eventId,
        file.id,
        cancel: token,
      );
      path = await platform.newTempPath();
      var shown = 0;
      await fetch(
        link.url,
        path,
        cancel: token,
        onProgress: (received, total) {
          final size = total > 0 ? total : file.byteSize;
          // One rebuild per percent, not per packet.
          final percent = (received * 100 ~/ size).clamp(0, 100);
          if (percent == shown ||
              token.isCancelled ||
              !_isCurrent(generation)) {
            return;
          }
          shown = percent;
          _set(file.id, Download(progress: percent / 100));
        },
      );
      if (token.isCancelled || !_isCurrent(generation)) return TapOutcome.done;
      if (file.kind == FileKind.photo) {
        final kept = await ref
            .read(photoStoreProvider)
            .keep(eventId, file.id, path);
        if (token.isCancelled || !_isCurrent(generation)) {
          // Stopped at the last moment: not on the screen, so not kept.
          if (ref.mounted) {
            await ref.read(photoStoreProvider).remove(eventId, file.id);
          }
          return TapOutcome.done;
        }
        if (kept == null) {
          _set(file.id, const Download(failed: true));
          return TapOutcome.done;
        }
        _set(file.id, null);
        _keepPhoto(file.id, kept);
        return TapOutcome.done;
      }
      final uri = await platform.save(
        path,
        name: safeFileName(file.name, file.contentType),
        mimeType: file.contentType,
        collection: switch (file.contentType.split('/').first) {
          'image' => SaveCollection.pictures,
          'audio' => SaveCollection.music,
          _ => SaveCollection.downloads,
        },
      );
      await store.put(userId, file.id, uri);
      if (!_isCurrent(generation)) return TapOutcome.done;
      _set(file.id, null);
      _mark(file.id, saved: true);
      return TapOutcome.saved;
    } on ApiException catch (e) {
      if (!token.isCancelled && _isCurrent(generation)) {
        _set(file.id, Download(failed: true, error: e));
      }
      return TapOutcome.done;
    } finally {
      if (identical(_tokens[file.id], token)) _tokens.remove(file.id);
      if (path != null) await platform.discard(path);
    }
  }

  void cancel(String fileId) {
    _tokens.remove(fileId)?.cancel();
    _set(fileId, null);
  }
}
