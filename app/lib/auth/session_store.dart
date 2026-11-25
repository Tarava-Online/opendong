import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:uuid/uuid.dart';

import '../api/api_models.dart';

/// Minimal key/value surface of the platform secure storage, so tests can use
/// an in-memory fake.
abstract interface class SecureKeyValueStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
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
}

/// Holds the session secrets.
///
/// - refresh token: secure storage only;
/// - device id: secure storage, created once per install, survives logout;
/// - access token: memory only, never persisted;
/// - the password, email codes and the email are never handed to this class.
class SessionStore {
  SessionStore(this._kv);

  static const refreshTokenKey = 'refresh_token';
  static const deviceIdKey = 'device_id';

  /// The only piece of group data kept on the device: which group was open.
  static const lastGroupIdKey = 'last_group_id';

  final SecureKeyValueStore _kv;
  String? _deviceId;

  /// Short-lived bearer token. Lost when the process dies, by design.
  String? accessToken;

  int _generation = 0;
  bool _loggingOut = false;
  Future<void> _queue = Future<void>.value();

  /// Changes whenever a session starts or is cleared. Work that began under an
  /// older value (a token refresh, a profile fetch) must drop its result.
  int get generation => _generation;

  /// Runs token storage operations one at a time, in call order, so a write
  /// that is still in flight can never land after a later delete.
  Future<T> _serialized<T>(Future<T> Function() operation) {
    final result = _queue.then((_) => operation());
    _queue = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  Future<String> deviceId() async {
    final cached = _deviceId;
    if (cached != null) return cached;
    var id = await _kv.read(deviceIdKey);
    if (id == null || id.isEmpty) {
      id = const Uuid().v4();
      await _kv.write(deviceIdKey, id);
    }
    return _deviceId = id;
  }

  Future<String?> readLastGroupId() =>
      _serialized(() => _kv.read(lastGroupIdKey));

  Future<void> saveLastGroupId(String groupId) =>
      _serialized(() => _kv.write(lastGroupIdKey, groupId));

  Future<String?> readRefreshToken() =>
      _serialized(() => _kv.read(refreshTokenKey));

  /// A new login: persists the refresh token, then keeps the access token in
  /// memory. Anything still running for an earlier session becomes stale.
  Future<void> saveTokens(TokenPair tokens) async {
    _loggingOut = false;
    await _save(tokens, ++_generation);
  }

  /// Stores the result of a refresh that began under [generation]. Returns
  /// false, keeping nothing, when that session is gone.
  Future<bool> saveRefreshedTokens(
    TokenPair tokens, {
    required int generation,
  }) => _save(tokens, generation);

  Future<bool> _save(TokenPair tokens, int generation) => _serialized(() async {
    if (generation != _generation) return false;
    // While logging out, refreshed tokens never reach storage. The access
    // token stays usable in memory so the revoke call can still succeed.
    if (!_loggingOut) await _kv.write(refreshTokenKey, tokens.refreshToken);
    if (generation != _generation) return false;
    accessToken = tokens.accessToken;
    return true;
  });

  /// Called before the server-side logout: from here until the next login or
  /// [clearSession], no token is persisted.
  void beginLogout() => _loggingOut = true;

  /// Logout / expiry: drops both tokens and the last open group, keeps the
  /// device id.
  Future<void> clearSession() {
    _generation++;
    _loggingOut = false;
    accessToken = null;
    return _serialized(() async {
      await _kv.delete(refreshTokenKey);
      await _kv.delete(lastGroupIdKey);
    });
  }
}
