import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/api_models.dart';
import 'package:dongino/api/auth_api.dart';
import 'package:dongino/api/auth_interceptor.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';

(AuthApi, FakeAdapter) _api(FakeHandler handler) {
  final adapter = FakeAdapter(handler);
  return (AuthApi(fakeDio(adapter)), adapter);
}

Matcher _apiError(ApiErrorCode code) =>
    throwsA(isA<ApiException>().having((e) => e.code, 'code', code));

void main() {
  test('meGet', () async {
    final (api, adapter) = _api((r) => jsonBody(200, meJson()));
    final me = await api.me();
    expect(adapter.requests.single.method, 'GET');
    expect(adapter.requests.single.path, '/v1/me');
    expect(me.displayName, 'Sara');
  });

  test('meUpdate sends only the changes; null clears', () async {
    final (api, adapter) = _api((r) => jsonBody(200, meJson(name: 'Mina')));
    final me = await api.updateMe({'display_name': 'Mina', 'iban': null});
    final req = adapter.requests.single;
    expect(req.method, 'PATCH');
    expect(req.path, '/v1/me');
    expect(req.body, {'display_name': 'Mina', 'iban': null});
    expect(me.displayName, 'Mina');
  });

  test('meAvatarPut is a multipart request with one file part', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(200, meJson(avatarUrl: 'https://files.example.org/a')),
    );
    final me = await api.uploadAvatar(Uint8List.fromList([1, 2, 3, 4]));
    final req = adapter.requests.single;
    expect(req.method, 'PUT');
    expect(req.path, '/v1/me/avatar');
    expect(
      req.headers[Headers.contentTypeHeader] as String,
      startsWith('multipart/form-data; boundary='),
    );
    final form = req.body! as FormData;
    expect(form.fields, isEmpty);
    expect(form.files.single.key, 'file');
    expect(form.files.single.value.filename, 'avatar');
    expect(form.files.single.value.length, 4);
    expect(me.avatarUrl, 'https://files.example.org/a');
  });

  test('meAvatarPut errors', () async {
    for (final (status, code, expected) in [
      (413, 'too_large', ApiErrorCode.tooLarge),
      (400, 'unsupported_image', ApiErrorCode.unsupportedImage),
      (429, 'rate_limited', ApiErrorCode.rateLimited),
      (503, 'unavailable', ApiErrorCode.unavailable),
    ]) {
      final (api, _) = _api((r) => errorBody(status, code));
      await expectLater(api.uploadAvatar(Uint8List(1)), _apiError(expected));
    }
    final (api, _) = _api((r) => jsonBody(422, {'detail': <Object>[]}));
    await expectLater(
      api.uploadAvatar(Uint8List(1)),
      _apiError(ApiErrorCode.validation),
    );
  });

  test('an upload is retried after a token refresh', () async {
    final session = SessionStore(
      MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'}),
    )..accessToken = 'expired';
    var uploads = 0;
    final adapter = FakeAdapter((r) {
      uploads++;
      return uploads == 1
          ? errorBody(401, 'unauthenticated')
          : jsonBody(200, meJson());
    });
    final dio = fakeDio(adapter);
    dio.interceptors.add(
      AuthInterceptor(
        dio: dio,
        session: session,
        refresh: (_, _) async => TokenPair.fromJson(tokensJson(access: 'new')),
        onSessionExpired: () {},
      ),
    );
    await AuthApi(dio).uploadAvatar(Uint8List.fromList([1, 2]));
    expect(adapter.requests, hasLength(2));
    expect(adapter.requests.last.authorization, 'Bearer new');
    final retried = adapter.requests.last.body! as FormData;
    expect(retried.files.single.value.length, 2);
  });

  test('meAvatarDelete', () async {
    final (api, adapter) = _api((r) => jsonBody(204, null));
    await api.deleteAvatar();
    expect(adapter.requests.single.method, 'DELETE');
    expect(adapter.requests.single.path, '/v1/me/avatar');
  });

  test('mePasswordChange', () async {
    final (api, adapter) = _api((r) => jsonBody(204, null));
    await api.changePassword(currentPassword: 'old pw', newPassword: 'new pw 12');
    final req = adapter.requests.single;
    expect(req.method, 'POST');
    expect(req.path, '/v1/me/password');
    expect(req.body, {
      'current_password': 'old pw',
      'new_password': 'new pw 12',
    });

    final (failing, _) = _api((r) => errorBody(403, 'wrong_password'));
    await expectLater(
      failing.changePassword(currentPassword: 'x', newPassword: 'y'),
      _apiError(ApiErrorCode.wrongPassword),
    );
  });

  test('meEmailSet always sends the current password', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(202, meJson(pendingEmail: 'new@example.org')),
    );
    final me = await api.setEmail(
      email: 'new@example.org',
      currentPassword: 'pw',
    );
    final req = adapter.requests.single;
    expect(req.method, 'PUT');
    expect(req.path, '/v1/me/email');
    expect(req.body, {'email': 'new@example.org', 'current_password': 'pw'});
    expect(me.pendingEmail, 'new@example.org');
  });

  test('meSessionsList', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(200, [
        sessionJson(id: 's1', name: 'Pixel', current: true),
        sessionJson(id: 's2', name: 'Tablet'),
      ]),
    );
    final sessions = await api.sessions();
    expect(adapter.requests.single.method, 'GET');
    expect(adapter.requests.single.path, '/v1/me/sessions');
    expect(sessions.map((s) => s.deviceName), ['Pixel', 'Tablet']);
    expect(sessions.first.current, isTrue);
    expect(sessions.last.lastSeenAt, DateTime.utc(2026, 11, 24, 12, 30));
  });

  test('a malformed session list is an unknown error', () async {
    final (api, _) = _api((r) => jsonBody(200, {'items': <Object>[]}));
    await expectLater(api.sessions(), _apiError(ApiErrorCode.unknown));
  });

  test('meSessionRevoke and meSessionsRevokeOthers', () async {
    final (api, adapter) = _api((r) => jsonBody(204, null));
    await api.revokeSession('6f1c9d2e-8a77-4c55-b0a4-2f7b9e0f1a33');
    await api.revokeOtherSessions();
    expect(adapter.requests.first.method, 'DELETE');
    expect(
      adapter.requests.first.path,
      '/v1/me/sessions/6f1c9d2e-8a77-4c55-b0a4-2f7b9e0f1a33',
    );
    expect(adapter.requests.last.method, 'POST');
    expect(adapter.requests.last.path, '/v1/me/sessions/revoke-others');

    final (failing, _) = _api((r) => errorBody(404, 'not_found'));
    await expectLater(
      failing.revokeSession('x'),
      _apiError(ApiErrorCode.notFound),
    );
  });

  test('meExport returns the document as JSON bytes', () async {
    final document = {
      'format_version': 1,
      'exported_at': '2026-11-25T00:00:00Z',
      'user': {'display_name': 'سارا'},
      'sessions': <Object>[],
    };
    final (api, adapter) = _api((r) => jsonBody(200, document));
    final bytes = await api.export();
    expect(adapter.requests.single.method, 'GET');
    expect(adapter.requests.single.path, '/v1/me/export');
    expect(jsonDecode(utf8.decode(bytes)), document);

    final (limited, _) = _api((r) => errorBody(429, 'rate_limited'));
    await expectLater(limited.export(), _apiError(ApiErrorCode.rateLimited));
  });

  test('meDelete sends confirm_balance only after confirmation', () async {
    final (api, adapter) = _api((r) => jsonBody(204, null));
    await api.deleteAccount(password: 'pw');
    await api.deleteAccount(password: 'pw', confirmBalance: true);
    expect(adapter.requests.first.method, 'POST');
    expect(adapter.requests.first.path, '/v1/me/delete');
    expect(adapter.requests.first.body, {'password': 'pw'});
    expect(adapter.requests.last.body, {
      'password': 'pw',
      'confirm_balance': true,
    });

    final (failing, _) = _api((r) => errorBody(409, 'balance_not_zero'));
    await expectLater(
      failing.deleteAccount(password: 'pw'),
      _apiError(ApiErrorCode.balanceNotZero),
    );
  });
}
