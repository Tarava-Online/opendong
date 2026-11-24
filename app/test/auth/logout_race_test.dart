import 'dart:async';

import 'package:dio/dio.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';

/// Remembers every write, so a token that was stored and deleted again is seen.
class _RecordingStore extends MemoryKeyValueStore {
  _RecordingStore() : super({SessionStore.refreshTokenKey: 'odr1_old'});

  final List<String> written = [];

  @override
  Future<void> write(String key, String value) {
    written.add(value);
    return super.write(key, value);
  }
}

/// A backend whose first refresh stays open until [refreshGate] completes. At
/// start-up `/v1/me` gets a 401, so a refresh is in flight right away.
class _Backend {
  final refreshGate = Completer<ResponseBody Function()>();
  final refreshStarted = Completer<void>();
  Completer<void>? logoutGate;

  /// When true, logout only accepts the refreshed access token.
  bool logoutNeedsFreshToken = false;

  late final FakeAdapter adapter = FakeAdapter((r) async {
    switch (r.path) {
      case '/v1/auth/refresh':
        if (!refreshStarted.isCompleted) refreshStarted.complete();
        return (await refreshGate.future)();
      case '/v1/auth/logout':
        if (logoutNeedsFreshToken && r.authorization != 'Bearer access-new') {
          return errorBody(401, 'unauthenticated');
        }
        await logoutGate?.future;
        return jsonBody(204, null);
      case '/v1/auth/login':
        return jsonBody(200, {
          'tokens': tokensJson(access: 'access-2', refresh: 'odr1_second'),
          'user': meJson(),
        });
      default:
        return r.authorization == 'Bearer access-new'
            ? jsonBody(200, meJson())
            : errorBody(401, 'unauthenticated');
    }
  });

  void completeRefresh() => refreshGate.complete(
    () => jsonBody(200, {
      'tokens': tokensJson(access: 'access-new', refresh: 'odr1_new'),
    }),
  );

  void rejectRefresh() =>
      refreshGate.complete(() => errorBody(401, 'invalid_token'));
}

Future<void> _drain() => Future<void>.delayed(const Duration(milliseconds: 20));

void main() {
  late _RecordingStore kv;
  late _Backend backend;
  late ProviderContainer container;

  AuthController auth() => container.read(authControllerProvider.notifier);
  AuthStatus status() => container.read(authControllerProvider).status;

  setUp(() async {
    kv = _RecordingStore();
    backend = _Backend();
    container = ProviderContainer.test(
      overrides: fakeBackendOverrides(backend.adapter, kv: kv),
    );
    container.listen(authControllerProvider, (_, _) {});
    await backend.refreshStarted.future;
  });

  void expectSignedOut() {
    expect(status(), AuthStatus.signedOut);
    expect(kv.data.containsKey(SessionStore.refreshTokenKey), isFalse);
    expect(kv.written, isNot(contains('odr1_new')));
    expect(container.read(sessionStoreProvider).accessToken, isNull);
  }

  test('a refresh that finishes after logout stores nothing', () async {
    await auth().logout();
    backend.completeRefresh();
    await _drain();
    expectSignedOut();
  });

  test('a refresh that finishes while logout is still running stores '
      'nothing', () async {
    backend.logoutGate = Completer<void>();
    final done = auth().logout();
    await _drain();
    backend.completeRefresh();
    await _drain();
    expect(kv.written, isNot(contains('odr1_new')));
    backend.logoutGate!.complete();
    await done;
    await _drain();
    expectSignedOut();
  });

  test('logout with an expired access token still revokes the session, '
      'without storing the refreshed token', () async {
    backend.logoutNeedsFreshToken = true;
    final done = auth().logout();
    await _drain();
    backend.completeRefresh();
    await done;
    await _drain();
    final revokes = backend.adapter.requests
        .where((r) => r.path == '/v1/auth/logout')
        .toList();
    expect(revokes.last.authorization, 'Bearer access-new');
    expectSignedOut();
  });

  for (final rejected in [false, true]) {
    test('an old refresh that ${rejected ? 'is rejected' : 'succeeds'} after '
        'a new login leaves the new session alone', () async {
      await auth().logout();
      await auth().login(phone: '09121234567', password: 'password-one');
      rejected ? backend.rejectRefresh() : backend.completeRefresh();
      await _drain();
      expect(status(), AuthStatus.signedIn);
      expect(kv.data[SessionStore.refreshTokenKey], 'odr1_second');
      expect(container.read(sessionStoreProvider).accessToken, 'access-2');
      expect(kv.written, isNot(contains('odr1_new')));
    });
  }
}
