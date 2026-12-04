import 'package:dio/dio.dart';

import '../auth/session_store.dart';
import 'api_error.dart';
import 'api_models.dart';
import 'auth_api.dart';

const String _retriedExtra = 'authRetried';

/// The session generation a request was first sent under.
const String _generationExtra = 'authGeneration';

/// Adds the bearer token and, on a 401 `unauthenticated`, refreshes the tokens
/// (one refresh at a time, shared by every waiting request) and retries the
/// request once. A request is never retried after its session was cleared or
/// replaced: that would send it as another account.
class AuthInterceptor extends Interceptor {
  AuthInterceptor({
    required this.dio,
    required this.session,
    required this.refresh,
    required this.onSessionExpired,
  });

  final Dio dio;
  final SessionStore session;

  /// Exchanges the refresh token (no bearer header, no interceptor retry).
  final Future<TokenPair> Function(String refreshToken, String deviceId)
  refresh;

  /// Called after the stored session was cleared because it is no longer valid.
  final void Function() onSessionExpired;

  Future<void>? _refreshing;

  /// The session generation [_refreshing] belongs to.
  int? _refreshingGeneration;

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) {
    // A retry already carries the token chosen in [onError]. It must not be
    // read again here: Dio runs this later, maybe under another session.
    if (options.extra[kSkipAuthExtra] != true &&
        options.extra[_retriedExtra] != true) {
      options.extra[_generationExtra] = session.generation;
      _attachToken(options);
    }
    handler.next(options);
  }

  @override
  Future<void> onError(
    DioException err,
    ErrorInterceptorHandler handler,
  ) async {
    final options = err.requestOptions;
    final isUnauthenticated =
        err.response?.statusCode == 401 &&
        ApiException.fromDio(err).code == ApiErrorCode.unauthenticated;
    if (!isUnauthenticated ||
        options.extra[kSkipAuthExtra] == true ||
        options.extra[_retriedExtra] == true ||
        options.extra[_generationExtra] != session.generation) {
      handler.next(err);
      return;
    }

    try {
      await _ensureFreshTokens(options.headers['Authorization'] as String?);
    } on ApiException catch (e) {
      handler.reject(
        DioException(
          requestOptions: options,
          response: err.response,
          type: DioExceptionType.badResponse,
          error: e,
        ),
      );
      return;
    }

    // The session may have been replaced while waiting.
    if (options.extra[_generationExtra] != session.generation) {
      handler.next(err);
      return;
    }

    options.extra[_retriedExtra] = true;
    // In the same synchronous step as the check above.
    _attachToken(options);
    // A multipart body can be sent only once: the retry needs a fresh copy.
    final data = options.data;
    if (data is FormData) options.data = data.clone();
    try {
      handler.resolve(await dio.fetch<Object?>(options));
    } on DioException catch (e) {
      handler.reject(e);
    }
  }

  void _attachToken(RequestOptions options) {
    final token = session.accessToken;
    if (token != null) options.headers['Authorization'] = 'Bearer $token';
  }

  /// [usedHeader] is the Authorization header the failed request carried: if
  /// the session already holds a newer token, another request refreshed in the
  /// meantime and no second refresh is needed.
  Future<void> _ensureFreshTokens(String? usedHeader) {
    final current = session.accessToken;
    if (current != null && 'Bearer $current' != usedHeader) {
      return Future<void>.value();
    }
    final generation = session.generation;
    final pending = _refreshing;
    if (pending != null && _refreshingGeneration == generation) return pending;
    late final Future<void> started;
    started = _refreshOnce(generation).whenComplete(() {
      if (identical(_refreshing, started)) _refreshing = null;
    });
    _refreshingGeneration = generation;
    return _refreshing = started;
  }

  /// A refresh whose session was cleared or replaced while it ran changes
  /// nothing: its tokens are dropped and it cannot expire the newer session.
  Future<void> _refreshOnce(int generation) async {
    const stale = ApiException(ApiErrorCode.invalidToken);
    final refreshToken = await session.readRefreshToken();
    if (generation != session.generation) throw stale;
    if (refreshToken == null) {
      await _expire();
      throw const ApiException(ApiErrorCode.invalidToken);
    }
    final deviceId = await session.deviceId();
    try {
      final tokens = await refresh(refreshToken, deviceId);
      final saved = await session.saveRefreshedTokens(
        tokens,
        generation: generation,
      );
      if (!saved) throw stale;
    } on ApiException catch (e) {
      if (e.code == ApiErrorCode.invalidToken &&
          generation == session.generation) {
        await _expire();
      }
      rethrow;
    }
  }

  Future<void> _expire() async {
    await session.clearSession();
    onSessionExpired();
  }
}
