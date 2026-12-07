import 'package:flutter/services.dart';

import 'billing_client.dart';

/// Talks to the Kotlin bridge of the `bazaar` flavor (Poolakey) over a
/// platform channel. Only that flavor registers the channel; anywhere else
/// every call ends as [BillingFailure.notAvailable].
class ChannelBillingClient implements BillingClient {
  ChannelBillingClient([MethodChannel? channel])
    : _channel = channel ?? const MethodChannel(channelName);

  static const channelName = 'dongino/billing';

  final MethodChannel _channel;

  @override
  bool get supported => true;

  @override
  Future<void> connect() => _call<void>('connect');

  @override
  Future<List<SkuDetail>> skuDetails(List<String> skus) async {
    final rows = await _call<List<Object?>>('skuDetails', {'skus': skus});
    return [
      for (final row in rows ?? const <Object?>[])
        if (row is Map && row['sku'] is String && row['price'] is String)
          SkuDetail(
            sku: row['sku']! as String,
            price: row['price']! as String,
            title: row['title'] is String ? row['title']! as String : '',
          ),
    ];
  }

  @override
  Future<BillingPurchase> purchase(
    String sku, {
    required String payload,
  }) async {
    final row = await _call<Map<Object?, Object?>>('purchase', {
      'sku': sku,
      'payload': payload,
    });
    return _purchase(row) ?? (throw const BillingException(BillingFailure.failed));
  }

  @override
  Future<List<BillingPurchase>> ownedPurchases() async {
    final rows = await _call<List<Object?>>('ownedPurchases');
    return [
      for (final row in rows ?? const <Object?>[])
        if (row is Map) ?_purchase(row),
    ];
  }

  @override
  Future<void> disconnect() async {
    try {
      await _channel.invokeMethod<void>('disconnect');
    } on PlatformException {
      // Nothing to release.
    } on MissingPluginException {
      // No bridge in this build.
    }
  }

  BillingPurchase? _purchase(Map<Object?, Object?>? row) {
    final sku = row?['sku'];
    final token = row?['token'];
    if (sku is! String || token is! String || token.isEmpty) return null;
    return BillingPurchase(sku: sku, token: token);
  }

  Future<T?> _call<T>(String method, [Map<String, Object?>? arguments]) async {
    try {
      return await _channel.invokeMethod<T>(method, arguments);
    } on MissingPluginException {
      throw const BillingException(BillingFailure.notAvailable);
    } on PlatformException catch (e) {
      // Only the code is read: the message may quote the store's answer.
      throw BillingException(switch (e.code) {
        'not_available' => BillingFailure.notAvailable,
        'cancelled' => BillingFailure.cancelled,
        'already_owned' => BillingFailure.alreadyOwned,
        _ => BillingFailure.failed,
      });
    }
  }
}
