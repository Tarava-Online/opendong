import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/config/app_config.dart';
import 'package:dongino/features/billing/purchase_screen.dart';
import 'package:dongino/features/profile/privacy_link.dart';
import 'package:dongino/features/profile/profile_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';
import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

void main() {
  test('the policy address is the public page, HTTPS', () {
    expect(
      AppConfig.privacyPolicyUrl,
      'https://dongino.tarava.online/privacy/',
    );
  });

  testWidgets('the profile menu links to the policy and opens it', (
    tester,
  ) async {
    final opened = <Uri>[];
    await pumpScreen(
      tester,
      const ProfileScreen(),
      overrides: [
        ...fakeBackendOverrides(FakeAdapter((r) => errorBody(500, 'x'))),
        authControllerProvider.overrideWith(SignedInAuthController.new),
        openPrivacyPageProvider.overrideWithValue((uri) async {
          opened.add(uri);
          return true;
        }),
      ],
    );

    final tile = find.byKey(const Key('privacy-link'));
    await tester.scrollUntilVisible(tile, 200);
    expect(find.text('سیاست حریم خصوصی'), findsOneWidget);
    await tester.tap(tile);
    await tester.pumpAndSettle();

    expect(opened, [Uri.parse(AppConfig.privacyPolicyUrl)]);
  });

  testWidgets('the purchase screen foot links to the policy', (tester) async {
    final opened = <Uri>[];
    final fakes = BillingFakes();
    await pumpScreen(
      tester,
      const PurchaseScreen(),
      overrides: [
        ...fakes.overrides,
        openPrivacyPageProvider.overrideWithValue((uri) async {
          opened.add(uri);
          return true;
        }),
      ],
    );

    final link = find.byKey(const Key('privacy-link'));
    await tester.scrollUntilVisible(link, 200);
    await tester.tap(link);
    await tester.pumpAndSettle();

    expect(opened, [Uri.parse(AppConfig.privacyPolicyUrl)]);
  });

  testWidgets('a phone with no browser gets a message, not a crash', (
    tester,
  ) async {
    final fakes = BillingFakes();
    await pumpScreen(
      tester,
      const PurchaseScreen(),
      overrides: [
        ...fakes.overrides,
        openPrivacyPageProvider.overrideWithValue((uri) async => false),
      ],
    );

    final link = find.byKey(const Key('privacy-link'));
    await tester.scrollUntilVisible(link, 200);
    await tester.tap(link);
    await tester.pumpAndSettle();

    expect(find.textContaining('باز کردن صفحه ممکن نشد'), findsOneWidget);
  });
}
