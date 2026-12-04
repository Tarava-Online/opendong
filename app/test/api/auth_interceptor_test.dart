import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/api_models.dart';
import 'package:dongino/api/auth_api.dart';
import 'package:dongino/api/auth_interceptor.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';

class _Rig {
  _Rig({
    required this.kv,
    required FakeHandler handler,
  }) {
    adapter = FakeAdapter(handler);
    dio = fakeDio(adapter);
    session = SessionStore(kv);
    api = AuthApi(dio);
    dio.interceptors.add(
      AuthInterceptor(
        dio: dio,
        session: session,
        refresh: (token, deviceId) =>
            api.refresh(refreshToken: token, deviceId: deviceId),
        onSessionExpired: () => expired++,
      ),
    );
  }

  final MemoryKeyValueStore kv;
  late final FakeAdapter adapter;
  late final Dio dio;
  late final SessionStore session;
  late final AuthApi api;
  int expired = 0;
}

void main() {
  test('two parallel 401s trigger exactly one refresh; both succeed', () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    final rig = _Rig(
      kv: kv,
      handler: (r) async {
        if (r.path == '/v1/auth/refresh') {
          // Slow enough for both requests to hit their 401 meanwhile.
          await Future<void>.delayed(const Duration(milliseconds: 30));
          return jsonBody(200, {
            'tokens': tokensJson(access: 'access-new', refresh: 'odr1_new'),
          });
        }
        return r.authorization == 'Bearer access-new'
            ? jsonBody(200, meJson())
            : errorBody(401, 'unauthenticated');
      },
    );
    rig.session.accessToken = 'access-stale';

    final results = await Future.wait([rig.api.me(), rig.api.me()]);

    expect(results, hasLength(2));
    expect(rig.adapter.count('/v1/auth/refresh'), 1);
    expect(rig.adapter.count('/v1/me'), 4); // 2 failures + 2 retries
    // The refresh call carried the stored token and this install's device id.
    final refreshBody =
        rig.adapter.requests.firstWhere((r) => r.path == '/v1/auth/refresh').body
            as Map;
    expect(refreshBody['refresh_token'], 'odr1_old');
    expect(refreshBody['device_id'], await rig.session.deviceId());
    // Rotation: the new refresh token is stored, the access token is not.
    expect(kv.data[SessionStore.refreshTokenKey], 'odr1_new');
    expect(rig.session.accessToken, 'access-new');
    expect(kv.data.values, isNot(contains('access-new')));
    expect(kv.data.values, isNot(contains('access-stale')));
    expect(rig.expired, 0);
  });

  test('a request that 401s after another already refreshed is retried '
      'without a second refresh', () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    final rig = _Rig(
      kv: kv,
      handler: (r) async {
        if (r.path == '/v1/auth/refresh') {
          return jsonBody(200, {'tokens': tokensJson(access: 'access-new')});
        }
        return r.authorization == 'Bearer access-new'
            ? jsonBody(200, meJson())
            : errorBody(401, 'unauthenticated');
      },
    );
    rig.session.accessToken = 'access-stale';
    await rig.api.me();
    // A late request still holding the stale token fails, then succeeds.
    rig.session.accessToken = 'access-new';
    final late = await rig.dio.get<Object?>(
      '/v1/me',
      options: Options(headers: {'Authorization': 'Bearer access-stale'}),
    );
    expect(late.statusCode, 200);
    expect(rig.adapter.count('/v1/auth/refresh'), 1);
  });

  test('refresh rejected with invalid_token clears the session', () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    final rig = _Rig(
      kv: kv,
      handler: (r) async {
        if (r.path == '/v1/auth/refresh') {
          await Future<void>.delayed(const Duration(milliseconds: 20));
          return errorBody(401, 'invalid_token');
        }
        return errorBody(401, 'unauthenticated');
      },
    );
    final deviceId = await rig.session.deviceId();
    rig.session.accessToken = 'access-stale';

    final outcomes = await Future.wait([
      rig.api.me().then<Object?>((_) => 'ok', onError: (Object e) => e),
      rig.api.me().then<Object?>((_) => 'ok', onError: (Object e) => e),
    ]);

    for (final o in outcomes) {
      expect(
        o,
        isA<ApiException>().having((e) => e.code, 'code', ApiErrorCode.invalidToken),
      );
    }
    expect(rig.adapter.count('/v1/auth/refresh'), 1);
    expect(rig.expired, 1);
    expect(kv.data.containsKey(SessionStore.refreshTokenKey), isFalse);
    expect(rig.session.accessToken, isNull);
    expect(kv.data[SessionStore.deviceIdKey], deviceId);
  });

  test('refresh failing for another reason keeps the session', () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    final rig = _Rig(
      kv: kv,
      handler: (r) => r.path == '/v1/auth/refresh'
          ? errorBody(503, 'unavailable')
          : errorBody(401, 'unauthenticated'),
    );
    await expectLater(
      rig.api.me(),
      throwsA(
        isA<ApiException>().having((e) => e.code, 'code', ApiErrorCode.unavailable),
      ),
    );
    expect(kv.data[SessionStore.refreshTokenKey], 'odr1_old');
    expect(rig.expired, 0);
  });

  test('the original request is retried only once', () async {
    final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    final rig = _Rig(
      kv: kv,
      handler: (r) => r.path == '/v1/auth/refresh'
          ? jsonBody(200, {'tokens': tokensJson(access: 'access-new')})
          : errorBody(401, 'unauthenticated'),
    );
    await expectLater(
      rig.api.me(),
      throwsA(
        isA<ApiException>().having(
          (e) => e.code,
          'code',
          ApiErrorCode.unauthenticated,
        ),
      ),
    );
    expect(rig.adapter.count('/v1/auth/refresh'), 1);
    expect(rig.adapter.count('/v1/me'), 2);
  });

  test('no stored refresh token: 401 signs the user out without a refresh',
      () async {
    final rig = _Rig(
      kv: MemoryKeyValueStore(),
      handler: (r) => errorBody(401, 'unauthenticated'),
    );
    await expectLater(rig.api.me(), throwsA(isA<ApiException>()));
    expect(rig.adapter.count('/v1/auth/refresh'), 0);
    expect(rig.expired, 1);
  });

  for (final (name, send) in <(String, Future<Object?> Function(_Rig))>[
    ('a request', (rig) => rig.dio.get<Object?>('/v1/me')),
    (
      'a multipart request',
      (rig) => rig.dio.post<Object?>(
        '/v1/me/avatar',
        data: FormData.fromMap({
          'file': MultipartFile.fromBytes([1, 2, 3], filename: 'a.png'),
        }),
      ),
    ),
  ]) {
    test('$name is not re-sent after another sign-in', () async {
      late final _Rig rig;
      rig = _Rig(
        kv: MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_a'}),
        handler: (r) async {
          // Sign-out and a new sign-in while the request is on its way.
          await rig.session.clearSession();
          await rig.session.saveTokens(
            TokenPair.fromJson(tokensJson(access: 'access-b')),
          );
          return errorBody(401, 'unauthenticated');
        },
      );
      rig.session.accessToken = 'access-a';

      await expectLater(
        send(rig),
        throwsA(
          isA<DioException>().having(
            (e) => e.response?.statusCode,
            'status',
            401,
          ),
        ),
      );

      expect(rig.adapter.requests.single.authorization, 'Bearer access-a');
      expect(rig.session.accessToken, 'access-b');
      expect(rig.expired, 0);
    });
  }

  test('a sign-in during the refresh: no retry', () async {
    late final _Rig rig;
    rig = _Rig(
      kv: MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_a'}),
      handler: (r) async {
        if (r.path != '/v1/auth/refresh') {
          return errorBody(401, 'unauthenticated');
        }
        await rig.session.clearSession();
        await rig.session.saveTokens(
          TokenPair.fromJson(tokensJson(access: 'access-b')),
        );
        return jsonBody(200, {'tokens': tokensJson(access: 'access-a2')});
      },
    );
    rig.session.accessToken = 'access-a';

    await expectLater(rig.api.me(), throwsA(isA<ApiException>()));

    expect(rig.adapter.count('/v1/me'), 1);
    expect(rig.session.accessToken, 'access-b');
    expect(rig.expired, 0);
  });

  test('a multipart request is retried after a refresh of the same session',
      () async {
    final rig = _Rig(
      kv: MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'}),
      handler: (r) {
        if (r.path == '/v1/auth/refresh') {
          return jsonBody(200, {'tokens': tokensJson(access: 'access-new')});
        }
        return r.authorization == 'Bearer access-new'
            ? jsonBody(200, meJson())
            : errorBody(401, 'unauthenticated');
      },
    );
    rig.session.accessToken = 'access-stale';

    final response = await rig.dio.post<Object?>(
      '/v1/me/avatar',
      data: FormData.fromMap({
        'file': MultipartFile.fromBytes([1, 2, 3], filename: 'a.png'),
      }),
    );

    expect(response.statusCode, 200);
    expect(rig.adapter.count('/v1/me/avatar'), 2);
    expect(rig.adapter.requests.last.authorization, 'Bearer access-new');
  });

  test('login 401 is not refreshed and carries no bearer header', () async {
    final rig = _Rig(
      kv: MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'}),
      handler: (r) => errorBody(401, 'invalid_credentials'),
    );
    rig.session.accessToken = 'access-1';
    await expectLater(
      rig.api.login(
        phone: '1',
        password: 'x',
        device: const DeviceInfo(deviceId: 'dev', name: 'Pixel'),
      ),
      throwsA(
        isA<ApiException>().having(
          (e) => e.code,
          'code',
          ApiErrorCode.invalidCredentials,
        ),
      ),
    );
    expect(rig.adapter.count('/v1/auth/refresh'), 0);
    expect(rig.adapter.requests.single.authorization, isNull);
  });
}
