import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';

import 'api_error.dart';
import 'api_models.dart';

/// `RequestOptions.extra` key: the request carries no bearer token and a 401 on
/// it is never refreshed (login, sign-up, recover, refresh).
const String kSkipAuthExtra = 'skipAuth';

/// Typed client for the `auth` and `me` tags of the contract. Every failure is
/// thrown as an [ApiException].
class AuthApi {
  AuthApi(this._dio);

  final Dio _dio;

  static final Options _public = Options(extra: {kSkipAuthExtra: true});

  Future<AuthResult> signup({
    required String phone,
    required String password,
    required String displayName,
    required DeviceInfo device,
  }) async {
    final json = await _send(
      'POST',
      '/v1/auth/signup',
      data: {
        'phone': phone,
        'password': password,
        'display_name': displayName,
        'device': device.toJson(),
      },
      options: _public,
    );
    return AuthResult.fromJson(json);
  }

  Future<AuthResult> login({
    required String phone,
    required String password,
    required DeviceInfo device,
  }) async {
    final json = await _send(
      'POST',
      '/v1/auth/login',
      data: {'phone': phone, 'password': password, 'device': device.toJson()},
      options: _public,
    );
    return AuthResult.fromJson(json);
  }

  Future<TokenPair> refresh({
    required String refreshToken,
    required String deviceId,
  }) async {
    final json = await _send(
      'POST',
      '/v1/auth/refresh',
      data: {'refresh_token': refreshToken, 'device_id': deviceId},
      options: _public,
    );
    return TokenPair.fromJson(json['tokens']! as Map<String, Object?>);
  }

  /// Asks the server to email a 6-digit reset code. Always 202, whether or not
  /// the number has an account or a verified email.
  Future<void> recoverRequest({required String phone}) async {
    await _send(
      'POST',
      '/v1/auth/recover/request',
      data: {'phone': phone},
      options: _public,
    );
  }

  Future<AuthResult> recover({
    required String phone,
    required String code,
    required String newPassword,
    required DeviceInfo device,
  }) async {
    final json = await _send(
      'POST',
      '/v1/auth/recover',
      data: {
        'phone': phone,
        'code': code,
        'new_password': newPassword,
        'device': device.toJson(),
      },
      options: _public,
    );
    return AuthResult.fromJson(json);
  }

  /// Stores [email] as the pending address and emails it a code (202 + Me).
  /// [currentPassword] is always required, also for the first email (403
  /// `wrong_password` when it is wrong).
  Future<Me> setEmail({
    required String email,
    required String currentPassword,
  }) async {
    final json = await _send(
      'PUT',
      '/v1/me/email',
      data: {'email': email, 'current_password': currentPassword},
    );
    return Me.fromJson(json);
  }

  Future<Me> verifyEmail({required String code}) async {
    final json = await _send('POST', '/v1/me/email/verify', data: {'code': code});
    return Me.fromJson(json);
  }

  /// Revokes the current session (bearer token required).
  Future<void> logout() async {
    await _send('POST', '/v1/auth/logout');
  }

  Future<Me> me() async => Me.fromJson(await _send('GET', '/v1/me'));

  /// Changes only the fields present in [changes] (`display_name`,
  /// `payment_card`, `iban`); a null value clears a card or IBAN.
  Future<Me> updateMe(Map<String, String?> changes) async =>
      Me.fromJson(await _send('PATCH', '/v1/me', data: changes));

  /// Uploads a profile photo. The server detects the type from the content, so
  /// the file name is a fixed one and says nothing about the original file.
  Future<Me> uploadAvatar(Uint8List bytes) async {
    final json = await _send(
      'PUT',
      '/v1/me/avatar',
      data: FormData.fromMap({
        'file': MultipartFile.fromBytes(bytes, filename: 'avatar'),
      }),
      options: Options(sendTimeout: const Duration(minutes: 2)),
    );
    return Me.fromJson(json);
  }

  Future<void> deleteAvatar() async {
    await _send('DELETE', '/v1/me/avatar');
  }

  /// The account says it is of age. The answer is not read: the profile is
  /// fetched again.
  Future<void> confirmAdult() async {
    await _send('POST', '/v1/me/adult-confirmation', data: {'confirm': true});
  }

  /// Takes the age confirmation back.
  Future<void> withdrawAdult() async {
    await _send('DELETE', '/v1/me/adult-confirmation');
  }

  /// The server revokes every other session on success.
  Future<void> changePassword({
    required String currentPassword,
    required String newPassword,
  }) async {
    await _send(
      'POST',
      '/v1/me/password',
      data: {
        'current_password': currentPassword,
        'new_password': newPassword,
      },
    );
  }

  /// Active sessions, newest activity first.
  Future<List<Session>> sessions() => _guard(() async {
    final body = await _request('GET', '/v1/me/sessions');
    return [
      for (final item in body! as List)
        Session.fromJson(Map<String, Object?>.from(item as Map)),
    ];
  });

  Future<void> revokeSession(String sessionId) async {
    await _send('DELETE', '/v1/me/sessions/${Uri.encodeComponent(sessionId)}');
  }

  Future<void> revokeOtherSessions() async {
    await _send('POST', '/v1/me/sessions/revoke-others');
  }

  /// The export document as indented UTF-8 JSON, ready to be written to a file.
  /// It holds personal data: never log or keep it.
  Future<Uint8List> export() async {
    final json = await _send('GET', '/v1/me/export');
    if (json.isEmpty) throw const ApiException(ApiErrorCode.unknown);
    return utf8.encode(const JsonEncoder.withIndent('  ').convert(json));
  }

  /// Deletes the account. [confirmBalance] is sent only after the user was told
  /// that their balance is not zero (409 `balance_not_zero`).
  Future<void> deleteAccount({
    required String password,
    bool confirmBalance = false,
  }) async {
    await _send(
      'POST',
      '/v1/me/delete',
      data: {
        'password': password,
        if (confirmBalance) 'confirm_balance': true,
      },
    );
  }

  Future<Map<String, Object?>> _send(
    String method,
    String path, {
    Object? data,
    Options? options,
  }) => _guard(() async {
    final body = await _request(method, path, data: data, options: options);
    if (body == null) return const <String, Object?>{};
    return Map<String, Object?>.from(body as Map);
  });

  /// The decoded JSON body, null when the response has none.
  Future<Object?> _request(
    String method,
    String path, {
    Object? data,
    Options? options,
  }) async {
    final response = await _dio.request<Object?>(
      path,
      data: data,
      options: (options ?? Options()).copyWith(method: method),
    );
    final body = response.data;
    if (body is! String) return body;
    return body.isEmpty ? null : jsonDecode(body);
  }

  /// Turns every failure into an [ApiException].
  Future<T> _guard<T>(Future<T> Function() operation) async {
    try {
      return await operation();
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    } on FormatException {
      throw const ApiException(ApiErrorCode.unknown);
    } on TypeError {
      throw const ApiException(ApiErrorCode.unknown);
    }
  }
}
