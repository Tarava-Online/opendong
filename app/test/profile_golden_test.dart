import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/features/profile/delete_account_screen.dart';
import 'package:dongino/features/profile/profile_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'helpers/fakes.dart';
import 'helpers/test_app.dart';

void main() {
  setUpAll(loadAppFonts);

  final overrides = [
    ...fakeBackendOverrides(FakeAdapter((r) => errorBody(500, 'x'))),
    authControllerProvider.overrideWith(SignedInAuthController.new),
  ];

  testWidgets('profile golden (fa, RTL, light)', (tester) async {
    await pumpScreen(tester, const ProfileScreen(), overrides: overrides);
    await expectLater(
      find.byType(MaterialApp),
      matchesGoldenFile('goldens/profile_light.png'),
    );
  });

  testWidgets('delete account golden (fa, RTL, light)', (tester) async {
    await pumpScreen(tester, const DeleteAccountScreen(), overrides: overrides);
    await expectLater(
      find.byType(MaterialApp),
      matchesGoldenFile('goldens/delete_account_light.png'),
    );
  });
}
