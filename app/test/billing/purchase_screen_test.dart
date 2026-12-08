import 'package:dongino/api/api_error.dart';
import 'package:dongino/billing/billing_api.dart';
import 'package:dongino/billing/billing_client.dart';
import 'package:dongino/events/event_providers.dart';
import 'package:dongino/features/billing/purchase_screen.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';
import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

void main() {
  testWidgets('shows the store prices, per 30 days and the saving', (
    tester,
  ) async {
    final fakes = BillingFakes();
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);

    expect(find.text('امکانات ویژه'), findsOneWidget);
    // Prices are exactly the store's text.
    expect(find.text('خرید (۱۳۵٬۰۰۰ تومان)'), findsOneWidget);
    expect(find.text('خرید (۲۳۹٬۰۰۰ تومان)'), findsOneWidget);
    expect(find.textContaining('هر ۳۰ روز: ۷۹٬۶۶۷ تومان'), findsOneWidget);
    expect(find.textContaining('۲۴٪ ارزان‌تر'), findsOneWidget);
    // The 30 day plan has no "per 30 days" line of its own.
    expect(find.textContaining('هر ۳۰ روز'), findsNWidgets(3));
  });

  testWidgets('a module that is not on sale has no card', (tester) async {
    final fakes = BillingFakes();
    // The store still knows every price; the server sells chat only.
    fakes.api.sold = {'chat_unlock'};
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    expect(find.text('چت دورهمی'), findsOneWidget);
    expect(find.text('فایل و عکس مشترک'), findsNothing);
  });

  testWidgets('what the user has stays visible when it left the shop', (
    tester,
  ) async {
    final fakes = BillingFakes();
    fakes.api
      ..sold = {'media_30d'}
      ..current = const Entitlements(
        loaded: true,
        enforced: true,
        chatActive: true,
      );
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    expect(find.text('چت دورهمی'), findsOneWidget);
    expect(find.text('فعال است'), findsOneWidget);
    expect(find.text('۳۰ روزه'), findsOneWidget);
  });

  testWidgets('an active media plan keeps its card with nothing to sell', (
    tester,
  ) async {
    final fakes = BillingFakes();
    fakes.api
      ..sold = {'chat_unlock'}
      ..current = const Entitlements(
        loaded: true,
        enforced: true,
        mediaActive: true,
      );
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    expect(find.text('فایل و عکس مشترک'), findsOneWidget);
    expect(find.text('فعال است'), findsOneWidget);
    expect(find.text('۳۰ روزه'), findsNothing);
  });

  testWidgets('a price the store did not send is not shown', (tester) async {
    final fakes = BillingFakes();
    fakes.client.prices.remove('media_365d');
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    expect(find.text('۳۶۵ روزه'), findsNothing);
    expect(find.text('۹۰ روزه'), findsOneWidget);
  });

  testWidgets('buying runs the flow and shows the active state', (
    tester,
  ) async {
    final fakes = BillingFakes();
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);

    await tester.tap(find.text('خرید (۱۳۵٬۰۰۰ تومان)'));
    await tester.pumpAndSettle();

    expect(fakes.api.binds, hasLength(1));
    expect(find.text('فعال است'), findsOneWidget);
    expect(find.text('خرید (۱۳۵٬۰۰۰ تومان)'), findsNothing);
    expect(find.textContaining('انجام شد'), findsOneWidget);
  });

  testWidgets('an unconfirmed purchase is never called a failure', (
    tester,
  ) async {
    final fakes = BillingFakes();
    fakes.api.bindErrors.add(
      const ApiException(ApiErrorCode.billingUnavailable, statusCode: 503),
    );
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);

    await tester.tap(find.text('خرید (۱۳۵٬۰۰۰ تومان)'));
    await tester.pumpAndSettle();

    expect(find.textContaining('نیازی به پرداخت دوباره نیست'), findsOneWidget);
    expect(find.textContaining('انجام نشد'), findsNothing);

    await tester.tap(find.text('تلاش دوباره'));
    await tester.pumpAndSettle();
    expect(find.text('فعال است'), findsOneWidget);
    expect(fakes.api.binds.map((b) => b.token).toSet(), hasLength(1));
  });

  testWidgets('a purchase of another account has its own message', (
    tester,
  ) async {
    final fakes = BillingFakes();
    fakes.api.bindErrors.add(
      const ApiException(
        ApiErrorCode.purchaseBoundToAnotherAccount,
        statusCode: 409,
      ),
    );
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    await tester.tap(find.text('خرید (۱۳۵٬۰۰۰ تومان)'));
    await tester.pumpAndSettle();
    expect(find.textContaining('به حساب دیگری'), findsOneWidget);
  });

  testWidgets('shows when the media plan ends', (tester) async {
    final fakes = BillingFakes();
    fakes.api.current = Entitlements(
      loaded: true,
      enforced: true,
      mediaActive: true,
      mediaValidUntil: DateTime.utc(2027, 3, 21, 12),
    );
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    expect(find.textContaining('فعال تا'), findsOneWidget);
    // One media subscription at a time: no other plan is offered.
    expect(find.text('خرید (۲۳۹٬۰۰۰ تومان)'), findsNothing);
    expect(find.text('خرید (۱۰۵٬۰۰۰ تومان)'), findsNothing);
    // The chat unlock is a different product and stays buyable.
    expect(find.text('خرید (۱۳۵٬۰۰۰ تومان)'), findsOneWidget);
  });

  testWidgets('a media subscription the store reports hides the plans', (
    tester,
  ) async {
    final fakes = BillingFakes();
    fakes.client.owned.add(
      const BillingPurchase(sku: BillingSku.media90, token: 'sub-token'),
    );
    // The server cannot confirm it yet, so the entitlement is not active.
    fakes.api.bindErrors.add(
      const ApiException(ApiErrorCode.billingUnavailable, statusCode: 503),
    );
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    expect(find.text('خرید (۲۳۹٬۰۰۰ تومان)'), findsNothing);
    expect(find.text('خرید (۱۰۵٬۰۰۰ تومان)'), findsNothing);
  });

  testWidgets('without the store the screen says buying is not possible', (
    tester,
  ) async {
    final fakes = BillingFakes();
    fakes.client.connectFailure = BillingFailure.notAvailable;
    await pumpScreen(tester, const PurchaseScreen(), overrides: fakes.overrides);
    expect(find.textContaining('خرید در این نسخه'), findsOneWidget);
    expect(find.textContaining('خرید ('), findsNothing);
  });

  group('profile entry', () {
    List<Override> app(BillingFakes fakes) => [
      ...fakes.overrides,
      groupsControllerProvider.overrideWith(FixedGroupsController.new),
      eventListProvider.overrideWith(EmptyEventListController.new),
    ];

    testWidgets('appears when the build can sell', (tester) async {
      await pumpApp(tester, overrides: app(BillingFakes()));
      await tester.tap(find.text('پروفایل'));
      await tester.pumpAndSettle();
      expect(find.text('امکانات ویژه'), findsOneWidget);
    });

    testWidgets('is hidden in a build without billing', (tester) async {
      final fakes = BillingFakes()..client.supported = false;
      await pumpApp(tester, overrides: app(fakes));
      await tester.tap(find.text('پروفایل'));
      await tester.pumpAndSettle();
      expect(find.text('امکانات ویژه'), findsNothing);
    });
  });
}
