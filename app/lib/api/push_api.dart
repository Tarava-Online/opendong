import 'package:dio/dio.dart';

import 'api_error.dart';

/// `GET /v1/me/push`.
class PushServerStatus {
  const PushServerStatus({
    required this.enabled,
    required this.subscribed,
    required this.servers,
    this.appServer,
  });

  factory PushServerStatus.fromJson(Map<String, Object?> json) =>
      PushServerStatus(
        enabled: json['enabled']! as bool,
        subscribed: json['subscribed']! as bool,
        servers: [for (final s in json['servers']! as List) s as String],
        appServer: json['app_server'] as String?,
      );

  /// Whether the operator configured push.
  final bool enabled;

  /// Whether this session has a subscription.
  final bool subscribed;

  /// The push server origins the distributor may use.
  final List<String> servers;

  /// The operator's own push server, which the app may poll itself. Null on an
  /// older server or when the operator named none.
  final String? appServer;
}

/// Typed client for the push endpoints (ADR-0008). Every failure is thrown as
/// an [ApiException]. The endpoint and keys are never logged.
class PushApi {
  PushApi(this._dio);

  final Dio _dio;

  static const _subscription = '/v1/me/push/subscription';

  Future<PushServerStatus> status() => _guard(() async {
    final response = await _dio.get<Object?>('/v1/me/push');
    return PushServerStatus.fromJson(
      Map<String, Object?>.from(response.data! as Map),
    );
  });

  Future<void> subscribe({
    required String endpoint,
    required String p256dh,
    required String auth,
  }) => _guard(() async {
    await _dio.put<Object?>(
      _subscription,
      data: {
        'endpoint': endpoint,
        'keys': {'p256dh': p256dh, 'auth': auth},
      },
    );
  });

  Future<void> unsubscribe() => _guard(() async {
    await _dio.delete<Object?>(_subscription);
  });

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
