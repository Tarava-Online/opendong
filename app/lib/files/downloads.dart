/// Downloads, one per tap and never by themselves. App-wide, so that leaving
/// the screen does not stop one.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../api/file_models.dart';
import '../auth/auth_providers.dart';
import 'file_name.dart';
import 'file_platform.dart';
import 'files_providers.dart';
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
  const DownloadsState({this.active = const {}, this.saved = const {}});

  /// By file id.
  final Map<String, Download> active;

  /// Ids of files that are on the phone.
  final Set<String> saved;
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
    state = DownloadsState(active: active, saved: state.saved);
  }

  void _mark(String fileId, {required bool saved}) {
    if (state.saved.contains(fileId) == saved) return;
    state = DownloadsState(
      active: state.active,
      saved: saved
          ? {...state.saved, fileId}
          : state.saved.difference({fileId}),
    );
  }

  /// Looks which of [fileIds] are still on the phone. Downloads nothing.
  Future<void> check(Iterable<String> fileIds) async {
    final userId = _userId;
    if (userId == null) return;
    final generation = _generation;
    final ids = fileIds.toList();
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
