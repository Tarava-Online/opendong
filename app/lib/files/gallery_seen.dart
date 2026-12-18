import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_providers.dart';
import '../groups/group_providers.dart';
import 'gallery_seen_store.dart';

export 'gallery_seen_store.dart' show GallerySeen;

/// What was seen of the current group's shared files; null until it is read,
/// and nothing counts as new until then.
final gallerySeenProvider =
    NotifierProvider<GallerySeenController, GallerySeen?>(
      GallerySeenController.new,
    );

class GallerySeenController extends Notifier<GallerySeen?> {
  /// Changes with account and group.
  int _epoch = 0;
  String? _userId;
  String? _groupId;
  late Future<void> _ready;

  GallerySeenStore get _store =>
      GallerySeenStore(ref.read(secureKeyValueStoreProvider));

  @override
  GallerySeen? build() {
    _userId = ref.watch(authControllerProvider.select((auth) => auth.user?.id));
    _groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
    final epoch = ++_epoch;
    _ready = Future.microtask(() => _load(epoch));
    return null;
  }

  bool _isCurrent(int epoch) => ref.mounted && epoch == _epoch;

  Future<void> _load(int epoch) async {
    if (!_isCurrent(epoch)) return;
    final userId = _userId;
    final groupId = _groupId;
    if (userId == null || groupId == null) return;
    final store = _store;
    final stored = await store.read(userId, groupId);
    if (!_isCurrent(epoch)) return;
    final seen = stored ?? GallerySeen(DateTime.now().toUtc());
    state = seen;
    if (stored == null) await store.write(userId, groupId, seen);
  }

  /// The gallery of [eventId] was shown up to the file added at [newest].
  Future<void> markSeen(String groupId, String eventId, DateTime newest) async {
    final epoch = _epoch;
    await _ready;
    final seen = state;
    if (!_isCurrent(epoch) || seen == null || groupId != _groupId) return;
    final before = seen.events[eventId];
    if (before != null && !newest.isAfter(before)) return;
    final next = GallerySeen(seen.since, {...seen.events, eventId: newest});
    state = next;
    await _store.write(_userId!, groupId, next);
  }
}
