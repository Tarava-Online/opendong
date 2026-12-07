import 'package:dongino/api/api_error.dart';
import 'package:dongino/billing/billing_api.dart';
import 'package:dongino/billing/billing_client.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/billing/purchase_controller.dart';
import 'package:dongino/config/app_config.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';

const _busy = ApiException(ApiErrorCode.billingUnavailable, statusCode: 503);
const _offline = ApiException(ApiErrorCode.network);

class _Rig {
  _Rig({FakeBillingClient? client, FakeBillingApi? api})
    : fakes = BillingFakes(client: client, api: api) {
    container = ProviderContainer(overrides: fakes.overrides);
    addTearDown(container.dispose);
    // Keeps the autoDispose controller alive for the length of the test.
    container.listen(purchaseControllerProvider, (_, _) {});
    container.listen(entitlementsProvider, (_, _) {});
  }

  final BillingFakes fakes;
  late final ProviderContainer container;

  FakeBillingClient get client => fakes.client;
  FakeBillingApi get api => fakes.api;
  PurchaseController get controller =>
      container.read(purchaseControllerProvider.notifier);
  PurchaseState get state => container.read(purchaseControllerProvider);
  Entitlements get entitlements => container.read(entitlementsProvider);
}

void main() {
  group('buying', () {
    test('intent, store screen with the payload, bind with the same payload', () async {
      final rig = _Rig();
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.api.intents, [BillingSku.chatUnlock]);
      expect(rig.client.purchaseCalls, [BillingSku.chatUnlock]);
      expect(rig.client.payloads, ['payload-1']);
      expect(rig.api.binds, hasLength(1));
      expect(rig.api.binds.single.sku, BillingSku.chatUnlock);
      expect(rig.api.binds.single.payload, 'payload-1');
      expect(rig.api.binds.single.token, 'token-1');
      expect(rig.state.phase, PurchasePhase.done);
      expect(rig.entitlements.chatActive, isTrue);
    });

    test('a subscription goes the same way', () async {
      final rig = _Rig();
      rig.api.afterBind = Entitlements(
        loaded: true,
        enforced: true,
        mediaActive: true,
        mediaValidUntil: DateTime.utc(2027, 1, 5),
      );
      await rig.controller.buy(BillingSku.media90);

      expect(rig.api.binds.single.sku, BillingSku.media90);
      expect(rig.state.phase, PurchasePhase.done);
      expect(rig.entitlements.mediaActive, isTrue);
      expect(rig.entitlements.mediaValidUntil, DateTime.utc(2027, 1, 5));
    });

    test('the user closing the store screen is not an error', () async {
      final rig = _Rig();
      rig.client.purchaseFailure = BillingFailure.cancelled;
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.state.phase, PurchasePhase.cancelled);
      expect(rig.api.binds, isEmpty);
      expect(rig.entitlements.chatActive, isFalse);
    });

    test('already owned: restores with the store token, no new intent', () async {
      final rig = _Rig();
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.chatUnlock, token: 'old-token'),
      );
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.api.intents, isEmpty);
      expect(rig.client.purchaseCalls, isEmpty);
      expect(rig.api.binds.single.token, 'old-token');
      expect(rig.api.binds.single.payload, isNull);
      expect(rig.state.phase, PurchasePhase.done);
    });

    test('the store saying "already owned" restores too', () async {
      // The store knows the purchase only once its screen has been asked.
      final rig = _Rig(
        client: _LateOwnership(
          const BillingPurchase(
            sku: BillingSku.chatUnlock,
            token: 'late-token',
          ),
        ),
      );
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.api.binds.single.token, 'late-token');
      expect(rig.api.binds.single.payload, isNull);
      expect(rig.state.phase, PurchasePhase.done);
    });

    test('a failed store call that charged is found by the owned check', () async {
      final rig = _Rig();
      rig.client.chargeThenFail = true;
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.api.binds.single.token, 'token-1');
      expect(rig.state.phase, PurchasePhase.done);
    });

    test('a store failure that charged nothing says failed', () async {
      final rig = _Rig();
      rig.client.purchaseFailure = BillingFailure.failed;
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.state.phase, PurchasePhase.failed);
      expect(rig.api.binds, isEmpty);
    });

    test('no intent means no store screen and a failure that costs nothing', () async {
      final rig = _Rig();
      rig.api.intentError = _offline;
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.client.purchaseCalls, isEmpty);
      expect(rig.state.phase, PurchasePhase.failed);
      expect(rig.state.error, ApiErrorCode.network);
    });

    test('a second tap while one purchase runs does nothing', () async {
      final rig = _Rig();
      final first = rig.controller.buy(BillingSku.chatUnlock);
      await rig.controller.buy(BillingSku.chatUnlock);
      await first;

      expect(rig.client.purchaseCalls, hasLength(1));
    });
  });

  group('the server does not confirm', () {
    test('503 keeps the purchase, never says failed, retry binds the same token', () async {
      final rig = _Rig();
      rig.api.bindErrors.add(_busy);
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.state.phase, PurchasePhase.pending);
      expect(rig.entitlements.chatActive, isFalse);

      await rig.controller.retry();
      expect(rig.state.phase, PurchasePhase.done);
      expect(rig.entitlements.chatActive, isTrue);
      expect(rig.api.binds, hasLength(2));
      expect(rig.api.binds[1].token, rig.api.binds[0].token);
      expect(rig.api.binds[1].payload, rig.api.binds[0].payload);
      // One purchase on the store, one intent.
      expect(rig.client.purchaseCalls, hasLength(1));
      expect(rig.api.intents, hasLength(1));
    });

    test('network loss mid flow is a pending purchase, retried idempotently', () async {
      final rig = _Rig();
      rig.api.bindErrors
        ..add(_offline)
        ..add(_offline);
      await rig.controller.buy(BillingSku.media30);
      expect(rig.state.phase, PurchasePhase.pending);
      await rig.controller.retry();
      expect(rig.state.phase, PurchasePhase.pending);
      await rig.controller.retry();
      expect(rig.state.phase, PurchasePhase.done);
      expect({for (final b in rig.api.binds) b.token}, {'token-1'});
      expect(rig.client.purchaseCalls, hasLength(1));
    });

    test('a rate limit is also only pending', () async {
      final rig = _Rig();
      rig.api.bindErrors.add(
        const ApiException(ApiErrorCode.rateLimited, statusCode: 429),
      );
      await rig.controller.buy(BillingSku.chatUnlock);
      expect(rig.state.phase, PurchasePhase.pending);
    });

    test('buying the same product again sends the waiting purchase, not a second one', () async {
      final rig = _Rig();
      rig.api.bindErrors.add(_busy);
      await rig.controller.buy(BillingSku.chatUnlock);
      await rig.controller.buy(BillingSku.chatUnlock);

      expect(rig.client.purchaseCalls, hasLength(1));
      expect(rig.state.phase, PurchasePhase.done);
    });

    test('409 says the purchase belongs to another account, and is final', () async {
      final rig = _Rig();
      rig.api.bindErrors.add(
        const ApiException(
          ApiErrorCode.purchaseBoundToAnotherAccount,
          statusCode: 409,
        ),
      );
      await rig.controller.buy(BillingSku.chatUnlock);
      expect(rig.state.phase, PurchasePhase.conflict);
      expect(rig.entitlements.chatActive, isFalse);
    });

    test('422 purchase_not_valid is a rejection', () async {
      final rig = _Rig();
      rig.api.bindErrors.add(
        const ApiException(ApiErrorCode.purchaseNotValid, statusCode: 422),
      );
      await rig.controller.buy(BillingSku.chatUnlock);
      expect(rig.state.phase, PurchasePhase.rejected);
    });
  });

  group('opening the screen', () {
    test('prices are the store\'s, filtered by what the server sells', () async {
      final rig = _Rig();
      rig.api.sold = {BillingSku.chatUnlock, BillingSku.media30};
      await rig.controller.open();

      expect(rig.state.catalog, CatalogStatus.ready);
      expect(rig.state.details.keys, {
        BillingSku.chatUnlock,
        BillingSku.media30,
      });
      expect(
        rig.state.details[BillingSku.chatUnlock]!.price,
        rig.client.prices[BillingSku.chatUnlock],
      );
      expect(rig.api.refreshes, greaterThanOrEqualTo(1));
    });

    test('no Bazaar: unavailable', () async {
      final rig = _Rig();
      rig.client.connectFailure = BillingFailure.notAvailable;
      await rig.controller.open();
      expect(rig.state.catalog, CatalogStatus.unavailable);
    });

    test('the build without billing reports "not available"', () async {
      const stub = UnavailableBillingClient();
      expect(stub.supported, isFalse);
      await expectLater(
        stub.connect(),
        throwsA(
          isA<BillingException>().having(
            (e) => e.failure,
            'failure',
            BillingFailure.notAvailable,
          ),
        ),
      );
      // Without the `bazaar` build flag the app's own client is the stub.
      final container = ProviderContainer();
      addTearDown(container.dispose);
      expect(container.read(billingClientProvider).supported, isFalse);
    });

    test('billing needs the bazaar flavor and the BILLING define', () {
      bool on(String? flavor, String billing) =>
          AppConfig.bazaarBillingFor(flavor: flavor, billing: billing);
      expect(on('bazaar', 'bazaar'), isTrue);
      expect(on('play', 'bazaar'), isFalse);
      expect(on('foss', 'bazaar'), isFalse);
      expect(on(null, 'bazaar'), isFalse);
      expect(on('bazaar', ''), isFalse);
    });

    test('a server without products sells nothing', () async {
      final rig = _Rig();
      rig.api.sold = {};
      await rig.controller.open();
      expect(rig.state.catalog, CatalogStatus.unavailable);
    });

    test('a server that cannot be reached is a failure to retry', () async {
      final rig = _Rig(api: _BrokenProducts());
      await rig.controller.open();
      expect(rig.state.catalog, CatalogStatus.failed);
    });

    test('a purchase the server does not know is restored on open', () async {
      final rig = _Rig();
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.media30, token: 'bazaar-token'),
      );
      rig.api.afterBind = const Entitlements(
        loaded: true,
        enforced: true,
        mediaActive: true,
      );
      await rig.controller.open();

      expect(rig.api.binds.single.token, 'bazaar-token');
      expect(rig.api.binds.single.payload, isNull);
      expect(rig.entitlements.mediaActive, isTrue);
    });

    test('nothing is sent for a purchase the entitlements already cover', () async {
      final rig = _Rig();
      rig.api.current = const Entitlements(
        loaded: true,
        enforced: true,
        chatActive: true,
      );
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.chatUnlock, token: 't'),
      );
      await rig.controller.open();
      expect(rig.api.binds, isEmpty);
    });

    test('a restore the server cannot confirm yet stays pending', () async {
      final rig = _Rig();
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.chatUnlock, token: 't'),
      );
      rig.api.bindErrors.add(_busy);
      await rig.controller.open();
      expect(rig.state.phase, PurchasePhase.pending);
      await rig.controller.retry();
      expect(rig.state.phase, PurchasePhase.done);
    });
  });

  group('one media subscription at a time', () {
    test('buy refuses a second plan and restores the one the store has', () async {
      final rig = _Rig();
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.media30, token: 'sub-token'),
      );
      rig.api.afterBind = const Entitlements(
        loaded: true,
        enforced: true,
        mediaActive: true,
      );
      await rig.controller.buy(BillingSku.media365);

      expect(rig.api.intents, isEmpty);
      expect(rig.client.purchaseCalls, isEmpty);
      expect(rig.api.binds.single.sku, BillingSku.media30);
      expect(rig.api.binds.single.token, 'sub-token');
      expect(rig.state.storeHasMedia, isTrue);
    });

    test('buy refuses a plan while the entitlement is active', () async {
      final rig = _Rig();
      rig.api.current = const Entitlements(
        loaded: true,
        enforced: true,
        mediaActive: true,
      );
      await rig.container.read(entitlementsProvider.notifier).refresh();
      await rig.controller.buy(BillingSku.media90);

      expect(rig.api.intents, isEmpty);
      expect(rig.client.purchaseCalls, isEmpty);
      expect(rig.api.binds, isEmpty);
    });

    test('the chat unlock is not blocked by a media subscription', () async {
      final rig = _Rig();
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.media30, token: 'sub-token'),
      );
      await rig.controller.buy(BillingSku.chatUnlock);
      expect(rig.client.purchaseCalls, [BillingSku.chatUnlock]);
    });
  });

  group('the quiet restore costs the server nothing it can avoid', () {
    const conflict = ApiException(
      ApiErrorCode.purchaseBoundToAnotherAccount,
      statusCode: 409,
    );
    const invalid = ApiException(
      ApiErrorCode.purchaseNotValid,
      statusCode: 422,
    );

    test('does not run before the entitlements have loaded', () async {
      final rig = _Rig();
      rig.api.refreshError = _busy;
      rig.api.entitlementsError = _busy;
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.chatUnlock, token: 't'),
      );
      await rig.controller.restoreQuietly();
      expect(rig.entitlements.loaded, isFalse);
      expect(rig.api.binds, isEmpty);

      await rig.controller.open();
      expect(rig.entitlements.loaded, isFalse);
      expect(rig.api.binds, isEmpty);
    });

    test('a 409 or 422 is never sent again and shows no banner', () async {
      final rig = _Rig();
      rig.client.owned.addAll(const [
        BillingPurchase(sku: BillingSku.chatUnlock, token: 'a'),
        BillingPurchase(sku: BillingSku.media30, token: 'b'),
      ]);
      rig.api.bindErrors
        ..add(conflict)
        ..add(invalid);
      await rig.controller.open();

      expect(rig.api.binds.map((b) => b.token), ['a', 'b']);
      expect(rig.state.phase, PurchasePhase.idle);

      await rig.controller.open();
      await rig.controller.restoreQuietly();
      expect(rig.api.binds, hasLength(2));
      expect(rig.state.phase, PurchasePhase.idle);
    });

    test('an explicit restore tap may show the answer, still without a call', () async {
      final rig = _Rig();
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.chatUnlock, token: 'a'),
      );
      rig.api.bindErrors.add(conflict);
      await rig.controller.open();
      expect(rig.state.phase, PurchasePhase.idle);

      await rig.controller.retry();
      expect(rig.state.phase, PurchasePhase.conflict);
      expect(rig.api.binds, hasLength(1));
    });

    test('a refused purchase does not stop the next one', () async {
      final rig = _Rig();
      rig.client.owned.addAll(const [
        BillingPurchase(sku: BillingSku.chatUnlock, token: 'a'),
        BillingPurchase(sku: BillingSku.media30, token: 'b'),
      ]);
      rig.api.bindErrors.add(conflict);
      rig.api.afterBind = const Entitlements(
        loaded: true,
        enforced: true,
        mediaActive: true,
      );
      await rig.controller.open();
      expect(rig.api.binds.map((b) => b.token), ['a', 'b']);
      expect(rig.entitlements.mediaActive, isTrue);
    });

    test('a user purchase still gets its banner', () async {
      final rig = _Rig();
      rig.api.bindErrors.add(conflict);
      await rig.controller.buy(BillingSku.chatUnlock);
      expect(rig.state.phase, PurchasePhase.conflict);
    });

    test('the app start restores once the entitlements have loaded', () async {
      final rig = _Rig();
      rig.client.owned.add(
        const BillingPurchase(sku: BillingSku.chatUnlock, token: 't'),
      );
      rig.container.listen(billingStartupProvider, (_, _) {});
      await rig.container.read(entitlementsProvider.notifier).refresh();
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);
      expect(rig.api.binds.map((b) => b.token), ['t']);
      expect(rig.entitlements.chatActive, isTrue);
    });
  });

  group('entitlements', () {
    test('start empty, load after the account signs in, keep state on failure', () async {
      final rig = _Rig();
      rig.api.current = Entitlements(
        loaded: true,
        enforced: true,
        chatActive: true,
        mediaActive: true,
        mediaValidUntil: DateTime.utc(2027, 2, 1),
      );
      expect(rig.entitlements.loaded, isFalse);
      await rig.container.read(entitlementsProvider.notifier).refresh();
      expect(rig.entitlements.chatActive, isTrue);
      expect(rig.entitlements.mediaValidUntil, DateTime.utc(2027, 2, 1));

      rig.api.refreshError = _busy;
      await rig.container.read(entitlementsProvider.notifier).refresh();
      // Falls back to the stored state; never drops it.
      expect(rig.entitlements.chatActive, isTrue);
    });

    test('parses the contract body', () {
      final e = Entitlements.fromJson({
        'enforced': true,
        'chat': {'active': true, 'source': 'purchase'},
        'media': {
          'active': true,
          'valid_until': '2027-01-05T10:00:00Z',
          'source': 'purchase',
          'ends_in_days': 30,
        },
      });
      expect(e.chatActive && e.mediaActive && e.enforced && e.loaded, isTrue);
      expect(e.mediaValidUntil, DateTime.utc(2027, 1, 5, 10));
    });
  });

  test('a purchase never prints its token', () {
    const purchase = BillingPurchase(sku: 'chat_unlock', token: 'secret-token');
    expect('$purchase', isNot(contains('secret-token')));
    expect('${const PurchaseIntent('secret-payload')}', isNot(contains('secret')));
  });
}

/// Owns nothing until the purchase screen has been asked, and says
/// "already owned" for it.
class _LateOwnership extends FakeBillingClient {
  _LateOwnership(this.late) {
    purchaseFailure = BillingFailure.alreadyOwned;
  }

  final BillingPurchase late;
  bool asked = false;

  @override
  Future<BillingPurchase> purchase(String sku, {required String payload}) {
    asked = true;
    return super.purchase(sku, payload: payload);
  }

  @override
  Future<List<BillingPurchase>> ownedPurchases() async =>
      asked ? [late] : const [];
}

class _BrokenProducts extends FakeBillingApi {
  @override
  Future<Set<String>> products() async => throw _offline;
}
