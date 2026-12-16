/// How far the shared files of each event were seen on this phone, for the
/// "new" badges. Only ids and the server's times; gone at the end of the
/// session.
library;

import 'dart:convert';

import '../storage/secure_key_value_store.dart';

/// One group. What was shared before [since] is not news: without it a new
/// phone would mark every old event.
class GallerySeen {
  const GallerySeen(this.since, [this.events = const {}]);

  final DateTime since;

  /// The time of the newest file shown, by event.
  final Map<String, DateTime> events;

  int countNew(String eventId, List<DateTime> times) {
    final seen = events[eventId];
    final after = seen != null && seen.isAfter(since) ? seen : since;
    return times.where((time) => time.isAfter(after)).length;
  }
}

class GallerySeenStore {
  const GallerySeenStore(this._kv);

  static const key = 'gallery_seen';

  /// The events kept per group, the newest ones.
  static const maxEvents = 200;

  final SecureKeyValueStore _kv;

  /// Null when there is nothing for [userId] in [groupId], or it is unreadable.
  Future<GallerySeen?> read(String userId, String groupId) async {
    final group = (await _groups(userId))[groupId];
    try {
      if (group is! Map) return null;
      return GallerySeen(DateTime.parse(group['since'] as String), {
        for (final MapEntry(:key, :value) in (group['events'] as Map).entries)
          key as String: DateTime.parse(value as String),
      });
    } on Object {
      return null;
    }
  }

  Future<void> write(String userId, String groupId, GallerySeen seen) async {
    final groups = await _groups(userId);
    final events = seen.events.entries.toList()
      ..sort((a, b) => b.value.compareTo(a.value));
    groups[groupId] = {
      'since': seen.since.toUtc().toIso8601String(),
      'events': {
        for (final MapEntry(:key, :value) in events.take(maxEvents))
          key: value.toUtc().toIso8601String(),
      },
    };
    try {
      await _kv.write(key, jsonEncode({'user': userId, 'groups': groups}));
    } on Exception {
      // Kept in memory until the app closes.
    }
  }

  Future<void> clear() async {
    try {
      await _kv.delete(key);
    } on Exception {
      // Bound to the user: another account ignores it.
    }
  }

  Future<Map<String, Object?>> _groups(String userId) async {
    try {
      final raw = await _kv.read(key);
      final json = raw == null ? null : jsonDecode(raw);
      if (json is Map && json['user'] == userId && json['groups'] is Map) {
        return Map<String, Object?>.from(json['groups'] as Map);
      }
    } on Exception {
      // Reads as "nothing yet".
    }
    return {};
  }
}
