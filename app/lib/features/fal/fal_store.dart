/// What the fal keeps on the phone: the poems shown in this round and the last
/// known right to open it. Nothing else, and nothing about people.
library;

import 'dart:convert';

import '../../storage/secure_key_value_store.dart';
import 'fal_access.dart';

class FalStore {
  const FalStore(this._kv);

  static const shownKey = 'fal_shown';
  static const accessKey = 'fal_access';

  final SecureKeyValueStore _kv;

  /// The ids shown in this round. Unreadable storage reads as "none".
  Future<List<String>> readShown() async {
    try {
      final raw = await _kv.read(shownKey);
      if (raw == null) return const [];
      final json = jsonDecode(raw);
      if (json is! List) return const [];
      return [
        for (final id in json)
          if (id is String) id,
      ];
    } on Exception {
      return const [];
    }
  }

  /// A failure only means the next draw may repeat a poem.
  Future<void> writeShown(List<String> ids) async {
    try {
      await _kv.write(shownKey, jsonEncode(ids));
    } on Exception {
      // Kept in memory by the screen until it closes.
    }
  }

  /// The last judged right of [userId] in [groupId], or null when there is
  /// none (another account or group, or unreadable storage).
  Future<FalAccess?> readAccess(String userId, String groupId) async {
    try {
      final raw = await _kv.read(accessKey);
      if (raw == null) return null;
      final json = jsonDecode(raw);
      if (json is Map &&
          json['user'] == userId &&
          json['group'] == groupId &&
          json['open'] is bool) {
        return (json['open'] as bool) ? FalAccess.open : FalAccess.locked;
      }
      return null;
    } on Exception {
      return null;
    }
  }

  Future<void> writeAccess(
    String userId,
    String groupId,
    FalAccess access,
  ) async {
    try {
      await _kv.write(
        accessKey,
        jsonEncode({
          'user': userId,
          'group': groupId,
          'open': access == FalAccess.open,
        }),
      );
    } on Exception {
      // The next judgement writes it again.
    }
  }
}
