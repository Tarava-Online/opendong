import 'dart:convert';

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

  Future<Map<String, Object?>> _send(
    String method,
    String path, {
    Object? data,
    Options? options,
  }) async {
    try {
      final response = await _dio.request<Object?>(
        path,
        data: data,
        options: (options ?? Options()).copyWith(method: method),
      );
      final body = response.data;
      if (body == null || (body is String && body.isEmpty)) return const {};
      final decoded = body is String ? jsonDecode(body) : body;
      return Map<String, Object?>.from(decoded! as Map);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    } on FormatException {
      throw const ApiException(ApiErrorCode.unknown);
    } on TypeError {
      throw const ApiException(ApiErrorCode.unknown);
    }
  }
}
