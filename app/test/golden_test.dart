import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'helpers/test_app.dart';

void main() {
  setUpAll(loadAppFonts);

  testWidgets('shell golden (light)', (tester) async {
    await pumpApp(tester);
    await precacheBrandLogo(tester);
    await expectLater(
      find.byType(MaterialApp),
      matchesGoldenFile('goldens/shell_light.png'),
    );
  });

  testWidgets('shell golden (dark)', (tester) async {
    await pumpApp(tester, brightness: Brightness.dark);
    await precacheBrandLogo(tester);
    await expectLater(
      find.byType(MaterialApp),
      matchesGoldenFile('goldens/shell_dark.png'),
    );
  });
}
