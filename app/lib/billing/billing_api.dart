import 'package:dio/dio.dart';

import '../api/api_error.dart';

/// What the account holds (`BillingEntitlements`, ADR-0011). Chat does not
/// expire; media is active while [mediaValidUntil] is in the future.
class Entitlements {
  const Entitlements({
    this.loaded = false,
    this.enforced = false,
    this.chatActive = false,
    this.mediaActive = false,
    this.mediaValidUntil,
  });

  factory Entitlements.fromJson(Map<String, Object?> json) {
    final chat = Map<String, Object?>.from(json['chat']! as Map);
    final media = Map<String, Object?>.from(json['media']! as Map);
    final until = media['valid_until'];
    return Entitlements(
      loaded: true,
      enforced: json['enforced']! as bool,
      chatActive: chat['active']! as bool,
      mediaActive: media['active']! as bool,
      mediaValidUntil: until is String ? DateTime.parse(until).toUtc() : null,
    );
  }

  /// False until the server has answered once.
  final bool loaded;

  /// The server acts on entitlements (the operator's switch). When false
  /// every check passes and no paywall is shown.
  final bool enforced;
  final bool chatActive;
  final bool mediaActive;
  final DateTime? mediaValidUntil;

  @override
  bool operator ==(Object other) =>
      other is Entitlements &&
      other.loaded == loaded &&
      other.enforced == enforced &&
      other.chatActive == chatActive &&
      other.mediaActive == mediaActive &&
      other.mediaValidUntil == mediaValidUntil;

  @override
  int get hashCode =>
      Object.hash(loaded, enforced, chatActive, mediaActive, mediaValidUntil);
}

/// A single-use payload for one Bazaar purchase. It is a secret of the
/// purchase in flight: held in memory, never printed.
class PurchaseIntent {
  const PurchaseIntent(this.payload);

  final String payload;

  @override
  String toString() => 'PurchaseIntent()';
}

/// Typed client for `/v1/billing/*`. Every failure is an [ApiException]. The
/// purchase token and the payload are never logged.
class BillingApi {
  BillingApi(this._dio);

  final Dio _dio;

  Future<Set<String>> products() => _guard(() async {
    final response = await _dio.get<Object?>('/v1/billing/products');
    final body = Map<String, Object?>.from(response.data! as Map);
    if (body['configured'] != true) return <String>{};
    return {
      for (final p in body['products']! as List)
        (p as Map)['sku']! as String,
    };
  });

  Future<Entitlements> entitlements() => _guard(() async {
    final response = await _dio.get<Object?>('/v1/billing/entitlements');
    return _entitlements(response);
  });

  Future<Entitlements> refresh() => _guard(() async {
    final response = await _dio.post<Object?>('/v1/billing/refresh');
    return _entitlements(response);
  });

  Future<PurchaseIntent> createIntent(String sku) => _guard(() async {
    final response = await _dio.post<Object?>(
      '/v1/billing/intents',
      data: {'sku': sku},
    );
    final body = Map<String, Object?>.from(response.data! as Map);
    return PurchaseIntent(body['payload']! as String);
  });

  /// Binds a store purchase to the account. Sending the same token again
  /// answers 200 and changes nothing, so a retry is always safe. Without a
  /// [payload] this is the restore path.
  Future<Entitlements> bindPurchase({
    required String sku,
    required String token,
    String? payload,
  }) => _guard(() async {
    final response = await _dio.post<Object?>(
      '/v1/billing/purchases',
      data: {
        'sku': sku,
        'purchase_token': token,
        'payload': ?payload,
      },
    );
    return _entitlements(response);
  });

  Entitlements _entitlements(Response<Object?> response) =>
      Entitlements.fromJson(Map<String, Object?>.from(response.data! as Map));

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
