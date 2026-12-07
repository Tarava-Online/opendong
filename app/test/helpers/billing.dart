import 'package:dongino/api/api_error.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/billing_api.dart';
import 'package:dongino/billing/billing_client.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

import 'fakes.dart';

/// The store, in memory. Prices are the store's own text.
class FakeBillingClient implements BillingClient {
  @override
  bool supported = true;

  /// What `connect` throws; null = it connects.
  BillingFailure? connectFailure;

  Map<String, String> prices = {
    BillingSku.chatUnlock: '۱۳۵٬۰۰۰ تومان',
    BillingSku.media30: '۱۰۵٬۰۰۰ تومان',
    BillingSku.media90: '۲۳۹٬۰۰۰ تومان',
    BillingSku.media180: '۴۶۹٬۰۰۰ تومان',
    BillingSku.media365: '۹۱۹٬۰۰۰ تومان',
  };

  /// What the store says the user owns.
  final List<BillingPurchase> owned = [];

  /// What the next `purchase` does: null = it succeeds (and the product is
  /// owned afterwards); a failure = it throws that.
  BillingFailure? purchaseFailure;

  /// The store charged, then failed to tell the app.
  bool chargeThenFail = false;

  final List<String> purchaseCalls = [];
  final List<String> payloads = [];
  int disconnects = 0;
  int _counter = 0;

  @override
  Future<void> connect() async {
    final failure = connectFailure;
    if (failure != null) throw BillingException(failure);
  }

  @override
  Future<List<SkuDetail>> skuDetails(List<String> skus) async => [
    for (final sku in skus)
      if (prices[sku] case final price?) SkuDetail(sku: sku, price: price),
  ];

  @override
  Future<BillingPurchase> purchase(
    String sku, {
    required String payload,
  }) async {
    purchaseCalls.add(sku);
    payloads.add(payload);
    final failure = purchaseFailure;
    if (failure != null) throw BillingException(failure);
    final bought = BillingPurchase(sku: sku, token: 'token-${++_counter}');
    owned.add(bought);
    if (chargeThenFail) throw const BillingException(BillingFailure.failed);
    return bought;
  }

  @override
  Future<List<BillingPurchase>> ownedPurchases() async => List.of(owned);

  @override
  Future<void> disconnect() async => disconnects++;
}

/// The server's billing routes. Answers are queued per call; an empty queue
/// answers with the default.
class FakeBillingApi implements BillingApi {
  Set<String> sold = {
    BillingSku.chatUnlock,
    BillingSku.media30,
    BillingSku.media90,
    BillingSku.media180,
    BillingSku.media365,
  };

  Entitlements current = const Entitlements(loaded: true, enforced: true);

  /// What a bind answers once the purchase is confirmed.
  Entitlements afterBind = const Entitlements(
    loaded: true,
    enforced: true,
    chatActive: true,
  );

  /// Errors the next binds throw, in order; then they succeed.
  final List<ApiException> bindErrors = [];
  ApiException? intentError;
  ApiException? refreshError;
  ApiException? entitlementsError;

  final List<({String sku, String token, String? payload})> binds = [];
  final List<String> intents = [];
  int refreshes = 0;
  int reads = 0;

  @override
  Future<Set<String>> products() async => sold;

  @override
  Future<Entitlements> entitlements() async {
    reads++;
    final error = entitlementsError;
    if (error != null) throw error;
    return current;
  }

  @override
  Future<Entitlements> refresh() async {
    refreshes++;
    final error = refreshError;
    if (error != null) throw error;
    return current;
  }

  @override
  Future<PurchaseIntent> createIntent(String sku) async {
    final error = intentError;
    if (error != null) throw error;
    intents.add(sku);
    return PurchaseIntent('payload-${intents.length}');
  }

  @override
  Future<Entitlements> bindPurchase({
    required String sku,
    required String token,
    String? payload,
  }) async {
    binds.add((sku: sku, token: token, payload: payload));
    if (bindErrors.isNotEmpty) throw bindErrors.removeAt(0);
    current = afterBind;
    return afterBind;
  }
}

class BillingFakes {
  BillingFakes({FakeBillingClient? client, FakeBillingApi? api})
    : client = client ?? FakeBillingClient(),
      api = api ?? FakeBillingApi();

  final FakeBillingClient client;
  final FakeBillingApi api;

  List<Override> get overrides => [
    authControllerProvider.overrideWith(SignedInAuthController.new),
    billingClientProvider.overrideWithValue(client),
    billingApiProvider.overrideWithValue(api),
  ];
}
