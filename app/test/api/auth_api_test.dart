import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/api_models.dart';
import 'package:dongino/api/auth_api.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';

const _device = DeviceInfo(
  deviceId: '6f1c9d2e-8a77-4c55-b0a4-2f7b9e0f1a33',
  name: 'Pixel Test',
);

Map<String, Object?> get _deviceJson => {
  'device_id': _device.deviceId,
  'name': 'Pixel Test',
  'platform': 'android',
};

void main() {
  group('request bodies follow the contract', () {
    test('signup', () async {
      final adapter = FakeAdapter(
        (r) => jsonBody(201, {
          'tokens': tokensJson(),
          'user': meJson(email: null),
        }),
      );
      final result = await AuthApi(fakeDio(adapter)).signup(
        phone: '09121234567',
        password: 'correct horse',
        displayName: 'Sara',
        device: _device,
      );
      final req = adapter.requests.single;
      expect(req.method, 'POST');
      expect(req.path, '/v1/auth/signup');
      expect(req.body, {
        'phone': '09121234567',
        'password': 'correct horse',
        'display_name': 'Sara',
        'device': _deviceJson,
      });
      expect(req.authorization, isNull);
      expect(result.user.email, isNull); // the app must ask for one
      expect(result.user.pendingEmail, isNull);
      expect(result.tokens.accessToken, 'access-1');
      expect(result.tokens.refreshToken, 'odr1_refresh-1');
      expect(result.tokens.expiresIn, 600);
      expect(result.user.displayName, 'Sara');
      expect(result.user.phone, '+989121234567');
      expect(result.user.avatarUrl, isNull);
      expect(result.user.createdAt, DateTime.utc(2026, 11, 24, 10));
    });

    test('login', () async {
      final adapter = FakeAdapter(
        (r) => jsonBody(200, {'tokens': tokensJson(), 'user': meJson()}),
      );
      final result = await AuthApi(fakeDio(adapter)).login(
        phone: '۰۹۱۲۱۲۳۴۵۶۷', // Persian digits are sent as typed
        password: 'pw-12345678',
        device: _device,
      );
      final req = adapter.requests.single;
      expect(req.path, '/v1/auth/login');
      expect(req.body, {
        'phone': '۰۹۱۲۱۲۳۴۵۶۷',
        'password': 'pw-12345678',
        'device': _deviceJson,
      });
      expect(result.user.email, 'sara@example.org');
    });

    test('refresh', () async {
      final adapter = FakeAdapter(
        (r) => jsonBody(200, {'tokens': tokensJson(access: 'a2')}),
      );
      final tokens = await AuthApi(
        fakeDio(adapter),
      ).refresh(refreshToken: 'odr1_old', deviceId: _device.deviceId);
      final req = adapter.requests.single;
      expect(req.path, '/v1/auth/refresh');
      expect(req.body, {
        'refresh_token': 'odr1_old',
        'device_id': _device.deviceId,
      });
      expect(tokens.accessToken, 'a2');
    });

    test('recoverRequest expects 202 with no body, no bearer header', () async {
      final adapter = FakeAdapter((r) => jsonBody(202, null));
      await AuthApi(fakeDio(adapter)).recoverRequest(phone: '09121234567');
      final req = adapter.requests.single;
      expect(req.method, 'POST');
      expect(req.path, '/v1/auth/recover/request');
      expect(req.body, {'phone': '09121234567'});
      expect(req.authorization, isNull);
    });

    test('recover sends `code` as typed and returns tokens + user', () async {
      final adapter = FakeAdapter(
        (r) => jsonBody(200, {'tokens': tokensJson(), 'user': meJson()}),
      );
      final result = await AuthApi(fakeDio(adapter)).recover(
        phone: '09121234567',
        code: '۱۲۳۴۵۶',
        newPassword: 'new-password-1',
        device: _device,
      );
      final req = adapter.requests.single;
      expect(req.path, '/v1/auth/recover');
      expect(req.body, {
        'phone': '09121234567',
        'code': '۱۲۳۴۵۶',
        'new_password': 'new-password-1',
        'device': _deviceJson,
      });
      expect(result.user.email, 'sara@example.org');
    });

    test('setEmail always sends current_password (202 + Me)', () async {
      final adapter = FakeAdapter(
        (r) => jsonBody(202, meJson(email: null, pendingEmail: 'a@example.org')),
      );
      final me = await AuthApi(
        fakeDio(adapter),
      ).setEmail(email: 'a@example.org', currentPassword: 'pw-12345678');
      final req = adapter.requests.single;
      expect(req.method, 'PUT');
      expect(req.path, '/v1/me/email');
      expect(req.body, {
        'email': 'a@example.org',
        'current_password': 'pw-12345678',
      });
      expect(me.email, isNull);
      expect(me.pendingEmail, 'a@example.org');
    });

    test('setEmail maps 403 wrong_password', () async {
      final adapter = FakeAdapter((r) => errorBody(403, 'wrong_password'));
      await expectLater(
        AuthApi(
          fakeDio(adapter),
        ).setEmail(email: 'a@example.org', currentPassword: 'nope-nope'),
        throwsA(
          isA<ApiException>().having(
            (e) => e.code,
            'code',
            ApiErrorCode.wrongPassword,
          ),
        ),
      );
    });

    test('verifyEmail', () async {
      final adapter = FakeAdapter((r) => jsonBody(200, meJson()));
      final me = await AuthApi(fakeDio(adapter)).verifyEmail(code: '123456');
      final req = adapter.requests.single;
      expect(req.method, 'POST');
      expect(req.path, '/v1/me/email/verify');
      expect(req.body, {'code': '123456'});
      expect(me.email, 'sara@example.org');
      expect(me.pendingEmail, isNull);
    });

    test('logout and me use GET/POST on the right paths', () async {
      final adapter = FakeAdapter(
        (r) => r.path == '/v1/me' ? jsonBody(200, meJson()) : jsonBody(204, null),
      );
      final api = AuthApi(fakeDio(adapter));
      await api.logout();
      final me = await api.me();
      expect(adapter.requests[0].method, 'POST');
      expect(adapter.requests[0].path, '/v1/auth/logout');
      expect(adapter.requests[1].method, 'GET');
      expect(adapter.requests[1].path, '/v1/me');
      expect(me.id, '0b9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d11');
    });
  });

  test('Session model parses the contract shape', () {
    final s = Session.fromJson({
      'id': 'c1b5b5a0-0000-4000-8000-000000000001',
      'device_name': 'Pixel',
      'platform': 'android',
      'created_at': '2026-11-24T10:00:00Z',
      'last_seen_at': '2026-11-24T11:00:00Z',
      'current': true,
    });
    expect(s.current, isTrue);
    expect(s.deviceName, 'Pixel');
  });

  group('error mapping', () {
    Future<ApiException> failWith(ResponseBody Function() body) async {
      final api = AuthApi(fakeDio(FakeAdapter((r) => body())));
      try {
        await api.login(phone: '1', password: 'x', device: _device);
      } on ApiException catch (e) {
        return e;
      }
      fail('expected an ApiException');
    }

    final cases = <String, (int, ApiErrorCode)>{
      'invalid_phone': (400, ApiErrorCode.invalidPhone),
      'weak_password': (400, ApiErrorCode.weakPassword),
      'invalid_display_name': (400, ApiErrorCode.invalidDisplayName),
      'invalid_email': (400, ApiErrorCode.invalidEmail),
      'invalid_code': (400, ApiErrorCode.invalidCode),
      'phone_unavailable': (409, ApiErrorCode.phoneUnavailable),
      'invalid_credentials': (401, ApiErrorCode.invalidCredentials),
      'invalid_token': (401, ApiErrorCode.invalidToken),
      'unauthenticated': (401, ApiErrorCode.unauthenticated),
      'unavailable': (503, ApiErrorCode.unavailable),
      'something_new': (500, ApiErrorCode.unknown),
    };
    cases.forEach((wire, expected) {
      test(wire, () async {
        final e = await failWith(() => errorBody(expected.$1, wire));
        expect(e.code, expected.$2);
        expect(e.statusCode, expected.$1);
      });
    });

    test('rate_limited carries Retry-After seconds', () async {
      final e = await failWith(
        () => errorBody(
          429,
          'rate_limited',
          headers: {
            'retry-after': ['42'],
          },
        ),
      );
      expect(e.code, ApiErrorCode.rateLimited);
      expect(e.retryAfterSeconds, 42);
    });

    test('rate_limited without a header has no wait', () async {
      final e = await failWith(() => errorBody(429, 'rate_limited'));
      expect(e.retryAfterSeconds, isNull);
    });

    test('422 is a validation error', () async {
      final e = await failWith(() => jsonBody(422, {'detail': []}));
      expect(e.code, ApiErrorCode.validation);
    });

    test('no answer is a network error', () async {
      final api = AuthApi(
        fakeDio(
          FakeAdapter(
            (r) => throw DioException.connectionError(
              requestOptions: RequestOptions(path: r.path),
              reason: 'offline',
            ),
          ),
        ),
      );
      await expectLater(
        api.login(phone: '1', password: 'x', device: _device),
        throwsA(
          isA<ApiException>().having((e) => e.code, 'code', ApiErrorCode.network),
        ),
      );
    });
  });
}
