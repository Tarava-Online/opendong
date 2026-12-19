import 'package:dongino/features/fal/fal_screen.dart';
import 'package:dongino/features/fal/iraj_fal_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fal_helpers.dart';

double _ratio(Color a, Color b) {
  final la = a.computeLuminance();
  final lb = b.computeLuminance();
  final hi = la > lb ? la : lb;
  final lo = la > lb ? lb : la;
  return (hi + 0.05) / (lo + 0.05);
}

/// Opens [screen] from a plain page so the app bar gets a back button.
Widget _from(Widget screen) => Builder(
  builder: (context) => Scaffold(
    body: TextButton(
      key: const Key('open'),
      onPressed: () => Navigator.of(
        context,
      ).push(MaterialPageRoute<void>(builder: (_) => screen)),
      child: const Text('open'),
    ),
  ),
);

Future<void> _check(
  WidgetTester tester,
  Widget screen,
  Brightness brightness,
) async {
  await pumpFal(
    tester,
    FalHarness(),
    home: _from(screen),
    brightness: brightness,
    settle: false,
  );
  await tester.tap(find.byKey(const Key('open')));
  for (var i = 0; i < 8; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  final bar = find.byType(AppBar);
  final background = Theme.of(tester.element(bar)).appBarTheme.backgroundColor!;
  final titles = find.descendant(of: bar, matching: find.byType(RichText));
  final titleColor = tester
      .widget<RichText>(titles.first)
      .text
      .style!
      .color!;
  expect(_ratio(titleColor, background), greaterThanOrEqualTo(4.5));

  final back = find.descendant(of: bar, matching: find.byType(BackButton));
  expect(back, findsOneWidget);
  final icon = tester.widget<Icon>(
    find.descendant(of: back, matching: find.byType(Icon)),
  );
  final disc = tester.widget<Container>(
    find.descendant(of: back, matching: find.byType(Container)).first,
  );
  final fill = (disc.decoration! as BoxDecoration).color!;
  // The icon sits on its disc.
  expect(_ratio(icon.color!, fill), greaterThanOrEqualTo(4.5));
}

void main() {
  for (final brightness in Brightness.values) {
    testWidgets('Hafez fal header is readable ($brightness)', (tester) async {
      await _check(tester, const FalScreen(), brightness);
    });
    testWidgets('Iraj fal header is readable ($brightness)', (tester) async {
      await _check(tester, const IrajFalScreen(), brightness);
    });
  }
}
