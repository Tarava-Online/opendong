import 'dart:io';

import 'package:dongino/features/fal/fal_author.dart';
import 'package:dongino/features/games/fun_badge.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fal_helpers.dart';

void main() {
  group('FunBadge contrast', () {
    for (final brightness in Brightness.values) {
      test('text on the gradient is at least 4.5:1 in $brightness', () {
        final colors = FunBadgeColors.of(brightness);
        expect(colors.minContrast, greaterThanOrEqualTo(4.5));
      });
    }
  });

  testWidgets('the Iraj tab carries the spicy badge, the Hafez tab does not', (
    tester,
  ) async {
    await pumpFal(tester, FalHarness());
    expect(find.byKey(const Key('fal-iraj-badge')), findsOneWidget);
    expect(find.byType(FunBadge), findsOneWidget);
    expect(find.text('رک ۱۸+'), findsOneWidget);
    expect(
      find.descendant(
        of: find.byKey(const Key('fal-author-iraj')),
        matching: find.byType(FunBadge),
      ),
      findsOneWidget,
    );
    expect(
      find.descendant(
        of: find.byKey(const Key('fal-author-hafez')),
        matching: find.byType(FunBadge),
      ),
      findsNothing,
    );
  });

  testWidgets('the header of the Iraj screen shows the badge too', (
    tester,
  ) async {
    await pumpFal(
      tester,
      FalHarness(),
      home: const Scaffold(body: FalAuthorSelector(current: FalAuthor.iraj)),
      brightness: Brightness.dark,
    );
    expect(find.byKey(const Key('fal-iraj-badge')), findsOneWidget);
    expect(find.text('🌶️'), findsOneWidget);
  });

  test('no plain «+۱۸» / «۱۸+» / «18+» left in lib', () {
    final plain = RegExp(r'\+۱۸|۱۸\+|18\+|18 \+|\+18');
    final hits = <String>[];
    for (final f in Directory('lib').listSync(recursive: true)) {
      if (f is! File || f.path.contains('/gen/')) continue;
      if (!f.path.endsWith('.dart') && !f.path.endsWith('.arb')) continue;
      final lines = f.readAsLinesSync();
      for (var i = 0; i < lines.length; i++) {
        if (!plain.hasMatch(lines[i])) continue;
        // The badge text itself is «Spicy 18+» / «رک ۱۸+».
        if (lines[i].contains('"gamesAdultBadge"')) continue;
        hits.add('${f.path}:${i + 1}: ${lines[i].trim()}');
      }
    }
    expect(hits, isEmpty);
  });
}
