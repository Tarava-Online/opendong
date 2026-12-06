import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:uuid/uuid.dart';

import '../api/api_models.dart';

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

  /// Which group was open.
  static const lastGroupIdKey = 'last_group_id';

  /// Invite codes created on this phone, so their creator can see them again:
  /// a JSON map `inviteId -> {"group_id": ..., "code": ...}`. The server keeps
  /// only a hash. With [lastGroupIdKey] this is all the group data kept on the
  /// device. Never logged.
  static const inviteCodesKey = 'invite_codes';

  final SecureKeyValueStore _kv;
  String? _deviceId;

  /// Short-lived bearer token. Lost when the process dies, by design.
  String? accessToken;

  int _generation = 0;
  bool _loggingOut = false;

  /// The stored invite codes belong to an earlier session and could not be
  /// removed yet.
  bool _discardStoredCodes = false;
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

  /// A new login (never a refresh): forgets what an earlier session left on
  /// the device, persists the refresh token, then keeps the access token in
  /// memory. Anything still running for an earlier session becomes stale.
  Future<void> saveTokens(TokenPair tokens) async {
    _loggingOut = false;
    await _save(tokens, ++_generation, newLogin: true);
  }

  /// Stores the result of a refresh that began under [generation]. Returns
  /// false, keeping nothing, when that session is gone.
  Future<bool> saveRefreshedTokens(
    TokenPair tokens, {
    required int generation,
  }) => _save(tokens, generation);

  Future<bool> _save(
    TokenPair tokens,
    int generation, {
    bool newLogin = false,
  }) => _serialized(() async {
    if (generation != _generation) return false;
    // Before the token is stored: if the app dies in between, the next start
    // is signed out and the next login does this again.
    if (newLogin) await _forgetEarlierSession();
    // While logging out, refreshed tokens never reach storage. The access
    // token stays usable in memory so the revoke call can still succeed.
    if (!_loggingOut) await _kv.write(refreshTokenKey, tokens.refreshToken);
    if (generation != _generation) return false;
    accessToken = tokens.accessToken;
    return true;
  });

  /// A session that was not cleared to the end (the app was killed meanwhile)
  /// must not hand its group data to the next one, maybe another account.
  /// Storage failures never fail the login.
  Future<void> _forgetEarlierSession() async {
    _discardStoredCodes = true;
    await _discardInviteCodes();
    try {
      await _kv.delete(lastGroupIdKey);
    } on Exception {
      // An id of a group the new account is not in is ignored.
    }
  }

  /// Deletes the stored codes, or overwrites them when deleting fails. While
  /// neither works, [_discardStoredCodes] keeps them from being read.
  Future<void> _discardInviteCodes() async {
    try {
      await _kv.delete(inviteCodesKey);
      _discardStoredCodes = false;
    } on Exception {
      try {
        await _kv.write(inviteCodesKey, '{}');
        _discardStoredCodes = false;
      } on Exception {
        // Tried again at the next use of the codes.
      }
    }
  }

  /// Called before the server-side logout: from here until the next login or
  /// [clearSession], no token is persisted.
  void beginLogout() => _loggingOut = true;

  /// The codes kept for [groupId], by invite id. Empty when storage cannot be
  /// read.
  Future<Map<String, String>> readInviteCodes(String groupId) =>
      _serialized(() async {
        try {
          return {
            for (final entry in (await _readInviteMap()).entries)
              if (entry.value.groupId == groupId) entry.key: entry.value.code,
          };
        } on Exception {
          return <String, String>{};
        }
      });

  /// Keeps the code of an invite just created. [generation] is the one read
  /// before the create call: when that session has ended since, nothing is
  /// written. False when the code was not kept; storage failures never throw.
  Future<bool> saveInviteCode({
    required String inviteId,
    required String groupId,
    required String code,
    required int generation,
  }) => _serialized(() async {
    bool stale() => generation != _generation || _loggingOut;
    if (stale()) return false;
    try {
      final codes = await _readInviteMap();
      if (stale()) return false;
      codes[inviteId] = (groupId: groupId, code: code);
      await _writeInviteMap(codes);
      return true;
    } on Exception {
      return false;
    }
  });

  /// Forgets a revoked invite's code.
  Future<void> removeInviteCode(String inviteId) =>
      _dropInviteCodes((id, groupId) => id == inviteId);

  /// Forgets the codes of [groupId] that are no longer active. Only ids in
  /// [storedBefore], read before the list of [activeIds] was asked for, are
  /// touched: a code created while that request ran is not in its answer.
  Future<void> pruneInviteCodes(
    String groupId, {
    required Set<String> storedBefore,
    required Set<String> activeIds,
  }) => _dropInviteCodes(
    (id, group) =>
        group == groupId &&
        storedBefore.contains(id) &&
        !activeIds.contains(id),
  );

  Future<void> _dropInviteCodes(
    bool Function(String inviteId, String groupId) test,
  ) => _serialized(() async {
    try {
      final codes = await _readInviteMap();
      final before = codes.length;
      codes.removeWhere((id, entry) => test(id, entry.groupId));
      if (codes.length != before) await _writeInviteMap(codes);
    } on Exception {
      // What stays behind is deleted when the session ends.
    }
  });

  /// Anything unreadable in the stored JSON counts as absent.
  Future<Map<String, ({String groupId, String code})>> _readInviteMap() async {
    final codes = <String, ({String groupId, String code})>{};
    if (_discardStoredCodes) {
      await _discardInviteCodes();
      return codes;
    }
    final raw = await _kv.read(inviteCodesKey);
    if (raw == null) return codes;
    Object? json;
    try {
      json = jsonDecode(raw);
    } on FormatException {
      return codes;
    }
    if (json is! Map<String, Object?>) return codes;
    for (final entry in json.entries) {
      if (entry.value case {
        'group_id': final String groupId,
        'code': final String code,
      }) {
        codes[entry.key] = (groupId: groupId, code: code);
      }
    }
    return codes;
  }

  Future<void> _writeInviteMap(
    Map<String, ({String groupId, String code})> codes,
  ) async {
    if (codes.isEmpty) {
      await _kv.delete(inviteCodesKey);
    } else {
      await _kv.write(
        inviteCodesKey,
        jsonEncode({
          for (final entry in codes.entries)
            entry.key: {
              'group_id': entry.value.groupId,
              'code': entry.value.code,
            },
        }),
      );
    }
    // Whatever was left over is replaced now.
    _discardStoredCodes = false;
  }

  /// Logout / expiry: drops both tokens, the last open group and the kept
  /// invite codes; keeps the device id.
  Future<void> clearSession() {
    _generation++;
    _loggingOut = false;
    accessToken = null;
    return _serialized(() async {
      // The codes go first: an app killed halfway must not be signed out
      // with them still there. One failing delete must not leave the others
      // undone.
      try {
        await _kv.delete(inviteCodesKey);
      } finally {
        try {
          await _kv.delete(refreshTokenKey);
        } finally {
          await _kv.delete(lastGroupIdKey);
        }
      }
    });
  }
}
