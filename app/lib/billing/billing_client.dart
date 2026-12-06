/// What the app needs from the store's billing service (ADR-0011), without the
/// store's library, so that tests can replace it and a build without Cafe
/// Bazaar links nothing of it.
library;

/// The products of ADR-0011. The server owns the list (`GET /v1/billing/
/// products`); these are the ones this app knows how to show.
abstract final class BillingSku {
  static const chatUnlock = 'chat_unlock';
  static const media30 = 'media_30d';
  static const media90 = 'media_90d';
  static const media180 = 'media_180d';
  static const media365 = 'media_365d';

  /// Media plans, shortest first.
  static const mediaPlans = [media30, media90, media180, media365];

  static const all = [chatUnlock, ...mediaPlans];

  /// Days of a media plan; null for anything else.
  static int? periodDays(String sku) => switch (sku) {
    media30 => 30,
    media90 => 90,
    media180 => 180,
    media365 => 365,
    _ => null,
  };

  static bool isSubscription(String sku) => periodDays(sku) != null;
}

/// A product as the store describes it. [price] is the store's own text and
/// is shown as it is: the app never hard-codes or rewrites a price.
class SkuDetail {
  const SkuDetail({required this.sku, required this.price, this.title = ''});

  final String sku;
  final String price;
  final String title;
}

/// A purchase the store reports. The token is a credential: it is held in
/// memory for the length of one call, never printed, stored or put in a
/// `toString`.
class BillingPurchase {
  const BillingPurchase({required this.sku, required this.token});

  final String sku;
  final String token;

  @override
  String toString() => 'BillingPurchase($sku)';
}

enum BillingFailure {
  /// This build has no store billing, or the store is not installed.
  notAvailable,

  /// The user closed the store's purchase screen.
  cancelled,

  /// The store says the user already owns the product.
  alreadyOwned,

  /// The store could not be reached or refused the call.
  failed,
}

class BillingException implements Exception {
  const BillingException(this.failure);

  final BillingFailure failure;

  @override
  String toString() => 'BillingException(${failure.name})';
}

/// The store's billing service. Every method throws [BillingException].
abstract interface class BillingClient {
  /// True when this build can sell at all (a compile-time fact, no I/O).
  bool get supported;

  /// Opens the connection to the store. Throws
  /// [BillingFailure.notAvailable] when the store is missing.
  Future<void> connect();

  /// Store details (the prices) of [skus]; unknown skus are left out.
  Future<List<SkuDetail>> skuDetails(List<String> skus);

  /// Starts the store's purchase screen for [sku]; [payload] is handed to the
  /// store as the developer payload. Throws [BillingFailure.cancelled] when
  /// the user backs out.
  Future<BillingPurchase> purchase(String sku, {required String payload});

  /// What the store says the user owns now: one-time products and running
  /// subscriptions. This is the restore path: nothing is kept on the phone.
  Future<List<BillingPurchase>> ownedPurchases();

  Future<void> disconnect();
}

/// The foss and play builds: nothing can be bought.
class UnavailableBillingClient implements BillingClient {
  const UnavailableBillingClient();

  @override
  bool get supported => false;

  Never _no() => throw const BillingException(BillingFailure.notAvailable);

  @override
  Future<void> connect() async => _no();

  @override
  Future<List<SkuDetail>> skuDetails(List<String> skus) async => _no();

  @override
  Future<BillingPurchase> purchase(
    String sku, {
    required String payload,
  }) async => _no();

  @override
  Future<List<BillingPurchase>> ownedPurchases() async => _no();

  @override
  Future<void> disconnect() async {}
}
