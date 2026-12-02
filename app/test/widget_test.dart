import 'package:dongino/auth/auth_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'helpers/fakes.dart';
import 'helpers/ledger.dart';
import 'helpers/test_app.dart';

void main() {
  setUpAll(loadAppFonts);

  testWidgets('shell renders RTL with three destinations', (tester) async {
    await pumpApp(tester);

    final context = tester.element(find.byType(NavigationBar));
    expect(Directionality.of(context), TextDirection.rtl);
    expect(Localizations.localeOf(context).languageCode, 'fa');
    expect(find.byType(NavigationDestination), findsNWidgets(3));
    expect(find.text('دورهمی‌ها'), findsWidgets);
    expect(find.text('تسویه و صندوق'), findsOneWidget);
    expect(find.text('پروفایل'), findsOneWidget);

    // RTL: the first destination is laid out at the right of the last one.
    final first = tester.getCenter(find.text('دورهمی‌ها').last);
    final last = tester.getCenter(find.text('پروفایل'));
    expect(first.dx, greaterThan(last.dx));

    expect(find.text('دورهمی جدید'), findsOneWidget);
  });

  testWidgets('switching tabs shows each screen and hides the FAB', (
    tester,
  ) async {
    await pumpApp(
      tester,
      overrides: [
        ...fakeBackendOverrides(FakeAdapter(emptyLedger)),
        authControllerProvider.overrideWith(SignedInAuthController.new),
      ],
    );

    await tester.tap(find.text('تسویه و صندوق'));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byType(AppBar), matching: find.text('تسویه و صندوق')), findsOneWidget);
    expect(find.text('دورهمی جدید'), findsNothing);

    await tester.tap(find.text('پروفایل'));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byType(AppBar), matching: find.text('پروفایل')), findsOneWidget);

    await tester.tap(find.text('دورهمی‌ها'));
    await tester.pumpAndSettle();
    expect(find.text('دورهمی جدید'), findsOneWidget);
  });
}
