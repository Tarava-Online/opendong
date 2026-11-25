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
