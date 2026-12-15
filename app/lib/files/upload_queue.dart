/// The files waiting to be shared, sent one after another (ADR-0009). App-wide,
/// so that leaving the screen loses nothing; held in memory only.
library;

import 'package:dio/dio.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:uuid/uuid.dart';

import '../api/api_error.dart';
import '../api/file_models.dart';
import '../auth/auth_providers.dart';
import 'downloads.dart';
import 'file_platform.dart';
import 'files_providers.dart';

/// The server's limit per file.
const int kMaxSharedFileBytes = 20 * 1024 * 1024;

/// Tries after a 503 or a lost answer before the queue gives up.
const List<Duration> kUploadRetryDelays = [
  Duration(seconds: 2),
  Duration(seconds: 5),
  Duration(seconds: 15),
];

enum UploadStatus {
  queued,
  preparing,
  uploading,

  /// Until it may be tried again.
  waiting,
  failed,
}

class UploadItem {
  const UploadItem({
    required this.uploadId,
    required this.groupId,
    required this.eventId,
    required this.name,
    required this.path,
    this.removeLocation = false,
    this.status = UploadStatus.queued,
    this.progress = 0,
    this.prepared = false,
    this.error,
  });

  /// One per chosen file, the same on every retry.
  final String uploadId;
  final String groupId;
  final String eventId;
  final String name;

  /// The copy in the app cache; empty when the file could not be read.
  final String path;

  /// Send a photo without the place it was taken.
  final bool removeLocation;
  final UploadStatus status;

  /// 0 to 1.
  final double progress;

  /// [path] is what is sent: it is not prepared again, so that a retry sends
  /// the same bytes.
  final bool prepared;

  /// Why it failed; null for a file the phone could not read.
  final ApiException? error;

  UploadItem copyWith({
    String? path,
    UploadStatus? status,
    double? progress,
    bool? prepared,
    ApiException? error,
  }) => UploadItem(
    uploadId: uploadId,
    groupId: groupId,
    eventId: eventId,
    name: name,
    path: path ?? this.path,
    removeLocation: removeLocation,
    status: status ?? this.status,
    progress: progress ?? this.progress,
    prepared: prepared ?? this.prepared,
    // Only a failed item keeps an error.
    error: error,
  );
}

class UploadedFile {
  const UploadedFile(this.eventId, this.file);

  final String eventId;
  final EventFile file;
}

class UploadState {
  const UploadState({this.items = const [], this.last});

  /// Everything not stored yet, in order.
  final List<UploadItem> items;

  /// The file stored most recently.
  final UploadedFile? last;
}

final uploadQueueProvider = NotifierProvider<UploadQueue, UploadState>(
  UploadQueue.new,
);

class UploadQueue extends Notifier<UploadState> {
  int _generation = 0;
  bool _running = false;
  CancelToken? _token;
  String? _sending;

  /// The items, also for the dispose callback, which may not read the state.
  List<UploadItem> _held = const [];

  void _set(List<UploadItem> items, UploadedFile? last) {
    _held = items;
    state = UploadState(items: items, last: last);
  }

  @override
  UploadState build() {
    // Another account never sends what this one picked.
    ref.watch(authControllerProvider.select((auth) => auth.user?.id));
    final platform = ref.watch(filePlatformProvider);
    _running = false;
    ref.onDispose(() {
      _generation++;
      _token?.cancel();
      _token = null;
      for (final item in _held) {
        platform.discard(item.path);
      }
      _held = const [];
    });
    return const UploadState();
  }

  void add(
    String groupId,
    String eventId,
    List<PickedItem> picked, {
    bool removeLocation = false,
  }) {
    if (picked.isEmpty) return;
    _set([
      ...state.items,
      for (final item in picked)
        UploadItem(
          uploadId: const Uuid().v4(),
          groupId: groupId,
          eventId: eventId,
          name: item.name,
          path: item.path,
          removeLocation: removeLocation,
        ),
    ], state.last);
    _pump();
  }

  void retry(String uploadId) {
    final item = _find(uploadId);
    if (item == null || item.status != UploadStatus.failed) return;
    _update(item.copyWith(status: UploadStatus.queued, progress: 0));
    _pump();
  }

  /// Sends again what was refused because [groupId] had no right to upload,
  /// after its gift has started.
  void retryUnpaid(String groupId) {
    _set([
      for (final item in state.items)
        item.groupId == groupId &&
                item.status == UploadStatus.failed &&
                item.error?.code == ApiErrorCode.mediaNotPaid
            ? item.copyWith(status: UploadStatus.queued, progress: 0)
            : item,
    ], state.last);
    _pump();
  }

  /// Takes a file out of the queue, also while it is sent.
  void remove(String uploadId) {
    final item = _find(uploadId);
    if (item == null) return;
    if (_sending == uploadId) _token?.cancel();
    _drop(uploadId);
    ref.read(filePlatformProvider).discard(item.path);
  }

  UploadItem? _find(String uploadId) =>
      state.items.where((i) => i.uploadId == uploadId).firstOrNull;

  /// Does nothing for an item that was removed meanwhile.
  void _update(UploadItem item) {
    _set([
      for (final other in state.items)
        other.uploadId == item.uploadId ? item : other,
    ], state.last);
  }

  void _drop(String uploadId, {UploadedFile? stored}) {
    _set([
      for (final item in state.items)
        if (item.uploadId != uploadId) item,
    ], stored ?? state.last);
  }

  bool _isCurrent(int generation) => ref.mounted && generation == _generation;

  Future<void> _pump() async {
    if (_running) return;
    _running = true;
    final generation = _generation;
    while (_isCurrent(generation)) {
      final next = state.items
          .where((i) => i.status == UploadStatus.queued)
          .firstOrNull;
      if (next == null) break;
      await _send(next.uploadId, generation);
    }
    if (_isCurrent(generation)) _running = false;
  }

  /// Sends one file, trying again where that helps. Returns when it is stored,
  /// failed or removed.
  Future<void> _send(String uploadId, int generation) async {
    final platform = ref.read(filePlatformProvider);
    final api = ref.read(filesApiProvider);
    final delay = ref.read(uploadDelayProvider);
    var attempt = 0;
    while (true) {
      if (!_isCurrent(generation)) return;
      var item = _find(uploadId);
      if (item == null) return;
      try {
        if (item.path.isEmpty) {
          _update(item.copyWith(status: UploadStatus.failed));
          return;
        }
        if (!item.prepared) {
          _update(item = item.copyWith(status: UploadStatus.preparing));
          final path = await platform.preparePhoto(
            item.path,
            removeLocation: item.removeLocation,
          );
          if (!_isCurrent(generation) || _find(uploadId) == null) {
            await platform.discard(path);
            return;
          }
          if (path != item.path) await platform.discard(item.path);
          _update(item = item.copyWith(path: path, prepared: true));
        }
        if (await platform.length(item.path) > kMaxSharedFileBytes) {
          throw const ApiException(ApiErrorCode.tooLarge);
        }
        final bytes = await platform.read(item.path);
        if (!_isCurrent(generation) || _find(uploadId) == null) return;
        _update(item = item.copyWith(status: UploadStatus.uploading));
        final token = _token = CancelToken();
        _sending = uploadId;
        var shown = 0;
        final file = await api.upload(
          item.groupId,
          item.eventId,
          uploadId: uploadId,
          name: item.name,
          bytes: bytes,
          cancel: token,
          onProgress: (sent, total) {
            if (total <= 0 || !_isCurrent(generation)) return;
            final percent = sent * 100 ~/ total;
            final current = _find(uploadId);
            if (percent == shown || current == null) return;
            shown = percent;
            _update(current.copyWith(progress: percent / 100));
          },
        );
        if (!_isCurrent(generation)) return;
        _drop(uploadId, stored: UploadedFile(item.eventId, file));
        // Who sent a photo sees it at once, without a download.
        await ref
            .read(downloadsProvider.notifier)
            .adoptPhoto(item.eventId, file, item.path);
        await platform.discard(item.path);
        return;
      } on ApiException catch (e) {
        if (!_isCurrent(generation)) return;
        final current = _find(uploadId);
        // Removed while it was sent.
        if (current == null) return;
        if (e.code == ApiErrorCode.rateLimited) {
          _update(current.copyWith(status: UploadStatus.waiting, progress: 0));
          await delay(Duration(seconds: e.retryAfterSeconds ?? 60));
          continue;
        }
        final lost =
            e.code == ApiErrorCode.network ||
            e.code == ApiErrorCode.unavailable ||
            (e.statusCode ?? 0) >= 500;
        if (lost && attempt < kUploadRetryDelays.length) {
          _update(current.copyWith(status: UploadStatus.waiting, progress: 0));
          await delay(kUploadRetryDelays[attempt++]);
          continue;
        }
        _fail(current, e, lost: lost);
        return;
      } on PlatformException catch (e) {
        _failLocal(
          uploadId,
          generation,
          e.code == 'unsupported_image'
              ? const ApiException(ApiErrorCode.unsupportedImage)
              : null,
        );
        return;
      } on Exception {
        _failLocal(uploadId, generation, null);
        return;
      }
    }
  }

  void _failLocal(String uploadId, int generation, ApiException? error) {
    if (!_isCurrent(generation)) return;
    final item = _find(uploadId);
    if (item == null) return;
    _update(item.copyWith(status: UploadStatus.failed, error: error));
  }

  /// A refused file does not stop the rest; a full quota, a closed event or no
  /// connection does.
  void _fail(UploadItem failed, ApiException error, {required bool lost}) {
    bool stops(UploadItem other) {
      if (lost) return true;
      return switch (error.code) {
        // The subscription belongs to the account, not to an event.
        ApiErrorCode.mediaNotPaid ||
        ApiErrorCode.serverStorageFull ||
        ApiErrorCode.unauthenticated ||
        ApiErrorCode.invalidToken => true,
        ApiErrorCode.groupStorageFull ||
        ApiErrorCode.giftFull => other.groupId == failed.groupId,
        ApiErrorCode.eventStorageFull ||
        ApiErrorCode.limitReached ||
        ApiErrorCode.notAttendee ||
        ApiErrorCode.notEditable ||
        ApiErrorCode.notFound => other.eventId == failed.eventId,
        _ => false,
      };
    }

    _set([
      for (final item in state.items)
        item.uploadId == failed.uploadId ||
                (item.status == UploadStatus.queued && stops(item))
            ? item.copyWith(
                status: UploadStatus.failed,
                progress: 0,
                error: error,
              )
            : item,
    ], state.last);
  }
}
