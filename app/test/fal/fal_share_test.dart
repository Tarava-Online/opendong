import 'dart:typed_data';

import 'package:dongino/features/fal/fal_share.dart';
import 'package:dongino/features/fal/hafez.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fal_helpers.dart';

int _u32(Uint8List b, int at) =>
    (b[at] << 24) | (b[at + 1] << 16) | (b[at + 2] << 8) | b[at + 3];

void main() {
  testWidgets('the share card is drawn off screen as a 1080 px wide PNG', (
    tester,
  ) async {
    late BuildContext context;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Builder(
            builder: (c) {
              context = c;
              return const SizedBox();
            },
          ),
        ),
      ),
    );
    final card = FalShareCard(
      poem: richPoem(),
      heading: 'فال حافظ',
      forLine: 'فال برای رضا',
      meaningTitle: 'تفسیر فال',
      footer: 'دونگینو · فقط برای سرگرمی',
    );
    final future = captureFalCard(context, card);
    await tester.pump();
    final png = await tester.runAsync(() => future);
    expect(png, isNotNull);
    // The PNG signature, then the IHDR width and height.
    expect(png!.sublist(0, 4), [137, 80, 78, 71]);
    expect(_u32(png, 16), 1080);
    expect(_u32(png, 20), greaterThan(1080 * 1.4));
    // The card left nothing behind on the screen.
    await tester.pump();
    expect(find.byType(FalShareCard), findsNothing);
  });

  testWidgets('a longer poem makes a taller card, not a stretched one', (
    tester,
  ) async {
    late BuildContext context;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (c) {
            context = c;
            return const SizedBox();
          },
        ),
      ),
    );
    Future<int> heightOf(FalShareCard card) async {
      final future = captureFalCard(context, card);
      await tester.pump();
      final png = await tester.runAsync(() => future);
      return _u32(png!, 20);
    }

    FalShareCard card(FalPoem poem) => FalShareCard(
      poem: poem,
      heading: 'فال حافظ',
      meaningTitle: 'تفسیر فال',
      footer: 'پایین',
    );
    final short = await heightOf(card(samplePoems(1).single));
    final long = await heightOf(card(longPoem()));
    expect(long, greaterThan(short));
  });
}
