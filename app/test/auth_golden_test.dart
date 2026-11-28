import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/features/auth/email_setup_screen.dart';
import 'package:dongino/features/auth/login_screen.dart';
import 'package:dongino/features/auth/recover_confirm_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'helpers/fakes.dart';
import 'helpers/test_app.dart';

void main() {
  setUpAll(loadAppFonts);

  final offline = fakeBackendOverrides(FakeAdapter((r) => errorBody(500, 'x')));

  testWidgets('login golden (fa, RTL, light)', (tester) async {
    await pumpScreen(tester, const LoginScreen(), overrides: offline);
    await precacheBrandLogo(tester);
    await expectLater(
      find.byType(MaterialApp),
      matchesGoldenFile('goldens/login_light.png'),
    );
  });

  testWidgets('email setup stage 1 golden (fa, RTL, light)', (tester) async {
    await pumpScreen(
      tester,
      const EmailSetupScreen(),
      overrides: [
        ...offline,
        authControllerProvider.overrideWith(NeedsEmailAuthController.new),
      ],
    );
    await expectLater(
      find.byType(MaterialApp),
      matchesGoldenFile('goldens/email_setup_light.png'),
    );
  });

  testWidgets('recover confirm golden (fa, RTL, light)', (tester) async {
    await pumpScreen(
      tester,
      const RecoverConfirmScreen(phone: '09121234567'),
      overrides: offline,
    );
    await expectLater(
      find.byType(MaterialApp),
      matchesGoldenFile('goldens/recover_confirm_light.png'),
    );
  });
}
