/// Which shared files this phone has already saved: file id to the saved item,
/// one map per account. Kept after logout, so that nothing is downloaded twice.
library;

import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_providers.dart';
import '../auth/session_store.dart';

class SavedFilesStore {
  SavedFilesStore(this._kv);

  final SecureKeyValueStore _kv;
  Future<void> _queue = Future<void>.value();

  static String keyFor(String userId) => 'saved_files_$userId';

  Future<T> _serialized<T>(Future<T> Function() operation) {
    final result = _queue.then((_) => operation());
    _queue = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  /// Empty when storage cannot be read.
  Future<Map<String, String>> all(String userId) =>
      _serialized(() => _read(userId));

  Future<void> put(String userId, String fileId, String uri) =>
      _change(userId, (map) => map[fileId] = uri);

  Future<void> remove(String userId, String fileId) =>
      _change(userId, (map) => map.remove(fileId));

  Future<void> _change(
    String userId,
    void Function(Map<String, String>) edit,
  ) => _serialized(() async {
    final map = await _read(userId);
    edit(map);
    try {
      await _kv.write(keyFor(userId), jsonEncode(map));
    } on Exception {
      // Not remembered: the file is offered for download again.
    }
  });

  Future<Map<String, String>> _read(String userId) async {
    try {
      final raw = await _kv.read(keyFor(userId));
      if (raw == null) return {};
      final json = jsonDecode(raw);
      if (json is! Map<String, Object?>) return {};
      return {
        for (final entry in json.entries)
          if (entry.value case final String uri) entry.key: uri,
      };
    } on Exception {
      return {};
    }
  }
}

final savedFilesStoreProvider = Provider<SavedFilesStore>(
  (ref) => SavedFilesStore(ref.watch(secureKeyValueStoreProvider)),
);
