/// The platform secure storage. On its own so that code without a session (the
/// background push job) can use it without importing `auth/`.
library;

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Minimal key/value surface of the platform secure storage, so tests can use
/// an in-memory fake.
abstract interface class SecureKeyValueStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);

  /// The names of every stored entry (never their values).
  Future<Set<String>> keyNames();
}

/// Android Keystore-backed storage (flutter_secure_storage).
class FlutterSecureKeyValueStore implements SecureKeyValueStore {
  const FlutterSecureKeyValueStore([
    this._storage = const FlutterSecureStorage(),
  ]);

  final FlutterSecureStorage _storage;

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) =>
      _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);

  @override
  Future<Set<String>> keyNames() async =>
      (await _storage.readAll()).keys.toSet();
}
