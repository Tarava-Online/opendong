import 'dart:async';

import 'package:dongino/api/api_models.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';

TokenPair _tokens() => TokenPair.fromJson(tokensJson(refresh: 'odr1_abc'));

void main() {
  test('device id is a UUID v4, created once and stable across restarts', () async {
    final kv = MemoryKeyValueStore();
    final first = await SessionStore(kv).deviceId();
    expect(
      first,
      matches(RegExp(
        r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$',
      )),
    );
    // "Restart": a new store over the same storage.
    final second = SessionStore(kv);
    expect(await second.deviceId(), first);
    expect(await second.deviceId(), first);
    expect(kv.data[SessionStore.deviceIdKey], first);
  });

  test('different installs get different device ids', () async {
    final a = await SessionStore(MemoryKeyValueStore()).deviceId();
    final b = await SessionStore(MemoryKeyValueStore()).deviceId();
    expect(a, isNot(b));
  });

  test('saveTokens persists only the refresh token', () async {
    final kv = MemoryKeyValueStore();
    final store = SessionStore(kv);
    await store.saveTokens(_tokens());
    expect(store.accessToken, 'access-1');
    expect(kv.data, {SessionStore.refreshTokenKey: 'odr1_abc'});
    expect(await SessionStore(kv).readRefreshToken(), 'odr1_abc');
    // A restarted process has no access token.
    expect(SessionStore(kv).accessToken, isNull);
  });

  test('logout clears the refresh token and last group, keeps the device id',
      () async {
    final kv = MemoryKeyValueStore();
    final store = SessionStore(kv);
    final deviceId = await store.deviceId();
    await store.saveTokens(_tokens());
    await store.saveLastGroupId('5b0e0c1e-0000-4000-8000-000000000001');

    await store.clearSession();

    expect(await store.readRefreshToken(), isNull);
    expect(await store.readLastGroupId(), isNull);
    expect(store.accessToken, isNull);
    expect(kv.data, {SessionStore.deviceIdKey: deviceId});
    expect(await SessionStore(kv).deviceId(), deviceId);
  });

  test('a clear during an in-flight token write still wins', () async {
    final kv = _SlowWriteStore();
    final store = SessionStore(kv);
    final saving = store.saveRefreshedTokens(
      _tokens(),
      generation: store.generation,
    );
    await kv.writeStarted.future;
    final clearing = store.clearSession();
    kv.release.complete();

    expect(await saving, isFalse);
    await clearing;
    expect(kv.data, isEmpty);
    expect(store.accessToken, isNull);
  });

  group('invite codes', () {
    Future<bool> save(
      SessionStore store,
      String id, {
      String group = 'g1',
      int? generation,
    }) => store.saveInviteCode(
      inviteId: id,
      groupId: group,
      code: 'CODE-$id',
      generation: generation ?? store.generation,
    );

    test('are kept per group across restarts', () async {
      final kv = MemoryKeyValueStore();
      final store = SessionStore(kv);
      expect(await save(store, 'i1'), isTrue);
      expect(await save(store, 'i2', group: 'g2'), isTrue);

      expect(await SessionStore(kv).readInviteCodes('g1'), {'i1': 'CODE-i1'});
      expect(await SessionStore(kv).readInviteCodes('g2'), {'i2': 'CODE-i2'});
      expect(kv.data.keys, [SessionStore.inviteCodesKey]);
    });

    test('are deleted when the session ends', () async {
      final kv = MemoryKeyValueStore();
      final store = SessionStore(kv);
      await save(store, 'i1');
      await store.clearSession();
      expect(kv.data, isEmpty);
    });

    test('are deleted even when another delete fails', () async {
      final kv = _FailingDelete(SessionStore.refreshTokenKey);
      final store = SessionStore(kv);
      await save(store, 'i1');
      await expectLater(store.clearSession(), throwsA(isA<Exception>()));
      expect(kv.data, isEmpty);
    });

    const leftover = '{"old":{"group_id":"g1","code":"CODE-old"}}';

    /// What a logout killed halfway, or before the fix, may leave behind.
    Map<String, String> leftovers() => {
      SessionStore.inviteCodesKey: leftover,
      SessionStore.lastGroupIdKey: 'g1',
    };

    test('left over are gone after a new login', () async {
      final kv = MemoryKeyValueStore(leftovers());
      final store = SessionStore(kv);
      await store.saveTokens(_tokens());
      expect(kv.data, {SessionStore.refreshTokenKey: 'odr1_abc'});
      expect(await store.readInviteCodes('g1'), isEmpty);
    });

    test('are kept by a token refresh', () async {
      final kv = MemoryKeyValueStore(leftovers());
      final store = SessionStore(kv);
      expect(
        await store.saveRefreshedTokens(
          _tokens(),
          generation: store.generation,
        ),
        isTrue,
      );
      expect(kv.data[SessionStore.inviteCodesKey], leftover);
      expect(kv.data[SessionStore.lastGroupIdKey], 'g1');
    });

    test('saved right after a login survive its wipe', () async {
      final store = SessionStore(MemoryKeyValueStore(leftovers()));
      // Not awaited: the save is queued behind the wipe.
      final login = store.saveTokens(_tokens());
      final saving = save(store, 'i1');
      await login;
      expect(await saving, isTrue);
      expect(await store.readInviteCodes('g1'), {'i1': 'CODE-i1'});
    });

    test('are deleted first, before the refresh token', () async {
      final kv = _DeleteLog();
      await SessionStore(kv).clearSession();
      expect(kv.deleted.first, SessionStore.inviteCodesKey);
      expect(kv.deleted, contains(SessionStore.refreshTokenKey));
    });

    test('failing to delete them still ends the session', () async {
      final kv = _FailingDelete(SessionStore.inviteCodesKey);
      final store = SessionStore(kv);
      await store.saveTokens(_tokens());
      await store.saveLastGroupId('g1');
      await expectLater(store.clearSession(), throwsA(isA<Exception>()));
      expect(kv.data.keys, isNot(contains(SessionStore.refreshTokenKey)));
      expect(kv.data.keys, isNot(contains(SessionStore.lastGroupIdKey)));
    });

    test('are overwritten when a login cannot delete them', () async {
      final kv = _FailingDelete(SessionStore.inviteCodesKey)
        ..data.addAll(leftovers());
      final store = SessionStore(kv);
      await store.saveTokens(_tokens());
      expect(kv.data[SessionStore.inviteCodesKey], '{}');
      expect(kv.data[SessionStore.refreshTokenKey], 'odr1_abc');
    });

    test('stay hidden while a login cannot remove them', () async {
      final kv = _StuckCodes()..data.addAll(leftovers());
      final store = SessionStore(kv);
      await store.saveTokens(_tokens());

      // The login worked, and the old codes are not shown.
      expect(store.accessToken, 'access-1');
      expect(kv.data[SessionStore.refreshTokenKey], 'odr1_abc');
      expect(await store.readInviteCodes('g1'), isEmpty);
      await store.removeInviteCode('old');

      // Storage works again: the next use removes them.
      kv.stuck = false;
      expect(await store.readInviteCodes('g1'), isEmpty);
      expect(kv.data.containsKey(SessionStore.inviteCodesKey), isFalse);
      expect(await save(store, 'i1'), isTrue);
      expect(await store.readInviteCodes('g1'), {'i1': 'CODE-i1'});
    });

    test('left over are not merged into a new save', () async {
      final kv = _StuckCodes()..data.addAll(leftovers());
      final store = SessionStore(kv);
      await store.saveTokens(_tokens());
      kv.stuck = false;
      expect(await save(store, 'i1'), isTrue);
      expect(await store.readInviteCodes('g1'), {'i1': 'CODE-i1'});
    });

    test('of an ended session are not written', () async {
      final kv = MemoryKeyValueStore();
      final store = SessionStore(kv);
      final generation = store.generation;
      await store.clearSession();
      expect(await save(store, 'i1', generation: generation), isFalse);
      // A new login does not revive the old call either.
      await store.saveTokens(_tokens());
      expect(await save(store, 'i1', generation: generation), isFalse);
      expect(kv.data.containsKey(SessionStore.inviteCodesKey), isFalse);
    });

    test('are not written during a logout', () async {
      final kv = MemoryKeyValueStore();
      final store = SessionStore(kv)..beginLogout();
      expect(await save(store, 'i1'), isFalse);
      expect(kv.data, isEmpty);
    });

    test('a clear during an in-flight code write still wins', () async {
      final kv = _SlowWriteStore();
      final store = SessionStore(kv);
      final saving = save(store, 'i1');
      await kv.writeStarted.future;
      final clearing = store.clearSession();
      kv.release.complete();
      await saving;
      await clearing;
      expect(kv.data, isEmpty);
    });

    test('pruning spares codes saved after the list was asked for', () async {
      final store = SessionStore(MemoryKeyValueStore());
      await save(store, 'revoked');
      await save(store, 'active');
      await save(store, 'other', group: 'g2');
      // A list request goes out now ...
      final before = (await store.readInviteCodes('g1')).keys.toSet();
      // ... a code is created while it runs, and its answer is older.
      await save(store, 'new');
      await store.pruneInviteCodes(
        'g1',
        storedBefore: {...before, 'other'},
        activeIds: {'active'},
      );

      expect((await store.readInviteCodes('g1')).keys, {'active', 'new'});
      expect((await store.readInviteCodes('g2')).keys, {'other'});
    });

    test('revoking removes one', () async {
      final store = SessionStore(MemoryKeyValueStore());
      await save(store, 'i1');
      await save(store, 'i2');
      await store.removeInviteCode('i1');
      expect(await store.readInviteCodes('g1'), {'i2': 'CODE-i2'});
    });

    for (final corrupt in [
      'not json',
      '[1]',
      '"text"',
      'null',
      '{"x":1,"y":{"group_id":2,"code":"A"},"z":{"group_id":"g1"}}',
    ]) {
      test('survive corrupt storage: $corrupt', () async {
        final store = SessionStore(
          MemoryKeyValueStore({SessionStore.inviteCodesKey: corrupt}),
        );
        expect(await store.readInviteCodes('g1'), isEmpty);
        await store.removeInviteCode('x');
        expect(await save(store, 'i1'), isTrue);
        expect(await store.readInviteCodes('g1'), {'i1': 'CODE-i1'});
      });
    }

    test('storage exceptions never reach the caller', () async {
      final store = SessionStore(_BrokenStore());
      expect(await save(store, 'i1'), isFalse);
      expect(await store.readInviteCodes('g1'), isEmpty);
      await store.removeInviteCode('i1');
      await store.pruneInviteCodes('g1', storedBefore: {}, activeIds: {});
    });
  });

  test('refreshed tokens of a cleared session are dropped', () async {
    final kv = MemoryKeyValueStore();
    final store = SessionStore(kv);
    final generation = store.generation;
    await store.clearSession();

    expect(
      await store.saveRefreshedTokens(_tokens(), generation: generation),
      isFalse,
    );
    expect(kv.data, isEmpty);
    expect(store.accessToken, isNull);
  });
}

class _FailingDelete extends MemoryKeyValueStore {
  _FailingDelete(this.failing);

  final String failing;

  @override
  Future<void> delete(String key) async {
    if (key == failing) throw Exception('storage');
    await super.delete(key);
  }
}

class _DeleteLog extends MemoryKeyValueStore {
  final deleted = <String>[];

  @override
  Future<void> delete(String key) async {
    deleted.add(key);
    await super.delete(key);
  }
}

/// The invite code entry can be neither deleted nor written while [stuck].
class _StuckCodes extends MemoryKeyValueStore {
  bool stuck = true;

  void _check(String key) {
    if (stuck && key == SessionStore.inviteCodesKey) {
      throw Exception('storage');
    }
  }

  @override
  Future<void> write(String key, String value) async {
    _check(key);
    await super.write(key, value);
  }

  @override
  Future<void> delete(String key) async {
    _check(key);
    await super.delete(key);
  }
}

class _BrokenStore extends MemoryKeyValueStore {
  @override
  Future<String?> read(String key) async => throw Exception('storage');

  @override
  Future<void> write(String key, String value) async =>
      throw Exception('storage');

  @override
  Future<void> delete(String key) async => throw Exception('storage');
}

class _SlowWriteStore extends MemoryKeyValueStore {
  final writeStarted = Completer<void>();
  final release = Completer<void>();

  @override
  Future<void> write(String key, String value) async {
    writeStarted.complete();
    await release.future;
    await super.write(key, value);
  }
}
