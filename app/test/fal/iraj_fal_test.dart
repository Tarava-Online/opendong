import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/fal/fal_frame.dart';
import 'package:dongino/features/fal/fal_screen.dart';
import 'package:dongino/features/fal/iraj_fal_screen.dart';
import 'package:dongino/features/fal/iraj_share.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/iraj_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../games/games_fixtures.dart';
import 'fal_helpers.dart';

// Invented placeholder lines: the repository never holds a real poem.
IrajPoem _poem({
  String id = 'p1',
  String title = 'عنوان آزمایشی ۱',
  String? summary = 'خلاصهٔ آزمایشی از معنی شعر.',
  String? sourceUrl = '/iraj/test/sh1',
}) => IrajPoem.fromJson({
  'id': id,
  'title': title,
  'form': 'masnavi',
  'source_url': sourceUrl,
  'lines': [
    'مصرع نخست آزمایشی',
    'مصرع دوم آزمایشی',
    'سطر میانی آزمایشی',
    'یک بند آزمایشی که پشت سر هم می‌آید',
  ],
  'positions': [0, 1, 2, -1],
  'summary': summary,
});

IrajPoem _longPoem() => IrajPoem.fromJson({
  'id': 'long',
  'title': 'بلند',
  'form': 'qasida',
  'lines': [
    for (var i = 0; i < 28; i++) 'سطر آزمایشی شمارهٔ $i',
  ],
  'positions': [for (var i = 0; i < 28; i++) i.isEven ? 0 : 1],
});

class _Harness extends FalHarness {
  _Harness(FakeGamesRepository repo) : super(gamesRepo: repo);

  FakeGamesRepository get repo => gamesRepo;

  @override
  List<Override> get overrides => [
    ...super.overrides,
    giftCodesOfferedProvider.overrideWithValue(false),
  ];
}

_Harness _harness({
  List<Object>? answers,
  String falIraj = 'open',
}) {
  final repo = FakeGamesRepository()
    ..homeAnswer = GamesHome.fromJson({
      'can_open': true,
      'fal_iraj': falIraj,
      'games': <Object>[],
    });
  repo.irajAnswers.addAll(answers ?? [_poem()]);
  return _Harness(repo);
}

Future<void> _pump(
  WidgetTester tester,
  _Harness h, {
  Widget home = const IrajFalScreen(),
  double textScale = 1.0,
}) => pumpFal(tester, h, home: home, textScale: textScale);

const _new = Key('fal-new');
const _share = Key('fal-share');

void main() {
  group('the Iraj fal screen', () {
    testWidgets('lays out couplets, a centred line and a paragraph', (
      tester,
    ) async {
      final h = _harness();
      await _pump(tester, h);
      expect(find.text('عنوان آزمایشی ۱'), findsOneWidget);
      final first = find.text('مصرع نخست آزمایشی');
      final second = find.text('مصرع دوم آزمایشی');
      // The second hemistich is indented from the start (right in RTL).
      expect(
        tester.getTopRight(second).dx,
        lessThan(tester.getTopRight(first).dx - 10),
      );
      // The centred line is in the middle of the page.
      final page = find.byKey(const Key('iraj-page'));
      final middle = find.text('سطر میانی آزمایشی');
      expect(
        tester.getCenter(middle).dx,
        closeTo(tester.getCenter(page).dx, 1),
      );
      expect(find.text('یک بند آزمایشی که پشت سر هم می‌آید'), findsOneWidget);
      expect(find.byKey(const Key('fal-author-iraj')), findsOneWidget);
      expect(find.text('فقط برای بزرگسالان و سرگرمی'), findsOneWidget);
    });

    testWidgets('the poem title is small and gold', (tester) async {
      await _pump(tester, _harness());
      final title = tester.widget<Text>(find.byKey(const Key('iraj-title')));
      expect(title.style!.color, falGold);
      expect(title.style!.fontSize, lessThan(18));
    });

    testWidgets('the meaning, its caption and the Ganjoor link', (
      tester,
    ) async {
      final h = _harness();
      await _pump(tester, h);
      final link = find.byKey(const Key('iraj-source-link'));
      await tester.ensureVisible(link);
      expect(find.text('معنی شعر'), findsOneWidget);
      expect(find.text('خلاصهٔ آزمایشی از معنی شعر.'), findsOneWidget);
      expect(find.byKey(const Key('iraj-summary-by')), findsOneWidget);
      await tester.tap(link);
      await tester.pump();
      expect(h.opened.single, Uri.https('ganjoor.net', '/iraj/test/sh1'));
    });

    testWidgets('no summary: no meaning section', (tester) async {
      await _pump(tester, _harness(answers: [_poem(summary: null)]));
      expect(find.text('معنی شعر'), findsNothing);
      expect(find.byKey(const Key('iraj-source-link')), findsNothing);
    });

    testWidgets('«فال تازه» fetches another poem each time', (tester) async {
      final h = _harness(
        answers: [_poem(), _poem(id: 'p2', title: 'عنوان آزمایشی ۲')],
      );
      await _pump(tester, h);
      expect(h.repo.irajCalls, 1);
      await tapVisible(tester, find.byKey(_new));
      expect(h.repo.irajCalls, 2);
      expect(find.text('عنوان آزمایشی ۲'), findsOneWidget);
      expect(find.text('عنوان آزمایشی ۱'), findsNothing);
    });

    testWidgets('403 says the fal is for adults only', (tester) async {
      await _pump(
        tester,
        _harness(
          answers: [
            const GamesException(GamesErrors.levelNotAllowed, statusCode: 403),
          ],
        ),
      );
      expect(
        find.text('فال ایرج میرزا فقط برای بزرگسالان است'),
        findsOneWidget,
      );
      expect(find.byKey(_new), findsNothing);
      expect(find.byKey(const Key('iraj-retry')), findsNothing);
    });

    testWidgets('404 says it is coming soon', (tester) async {
      await _pump(
        tester,
        _harness(
          answers: [
            const GamesException(GamesErrors.falUnavailable, statusCode: 404),
          ],
        ),
      );
      expect(find.byKey(const Key('iraj-error')), findsOneWidget);
      expect(find.text('فال ایرج میرزا به‌زودی'), findsOneWidget);
    });

    testWidgets('another error uses the games text and can be retried', (
      tester,
    ) async {
      final h = _harness(
        answers: [const GamesException(GamesErrors.network), _poem()],
      );
      await _pump(tester, h);
      expect(find.byKey(const Key('iraj-error')), findsOneWidget);
      await tapVisible(tester, find.byKey(const Key('iraj-retry')));
      expect(find.text('عنوان آزمایشی ۱'), findsOneWidget);
      expect(find.byKey(const Key('iraj-error')), findsNothing);
    });

    testWidgets('a failed new fal leaves the error, not the old poem', (
      tester,
    ) async {
      final h = _harness(
        answers: [
          _poem(),
          const GamesException(GamesErrors.levelNotAllowed, statusCode: 403),
        ],
      );
      await _pump(tester, h);
      await tapVisible(tester, find.byKey(_new));
      expect(find.text('عنوان آزمایشی ۱'), findsNothing);
      expect(
        find.text('فال ایرج میرزا فقط برای بزرگسالان است'),
        findsOneWidget,
      );
    });

    testWidgets('a long poem scrolls and does not overflow', (tester) async {
      await _pump(tester, _harness(answers: [_longPoem()]), textScale: 1.3);
      expect(tester.takeException(), isNull);
      await tester.scrollUntilVisible(
        find.byKey(const Key('iraj-disclaimer')),
        300,
        scrollable: find.byType(Scrollable).first,
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('no overflow at text scale 1.3 on 360x640', (tester) async {
      await _pump(tester, _harness(), textScale: 1.3);
      expect(tester.takeException(), isNull);
      final link = find.byKey(const Key('iraj-source-link'));
      await tester.ensureVisible(link);
      await tester.pump();
      expect(tester.takeException(), isNull);
    });
  });

  group('sharing', () {
    testWidgets('the picture goes through the image provider', (tester) async {
      final h = _harness();
      await _pump(tester, h);
      await tapVisible(tester, find.byKey(_share));
      expect(h.sharedImages, hasLength(1));
      expect(h.sharedImages.single.png, FalHarness.fakePng);
      final card = h.cards.single as IrajShareCard;
      expect(card.heading, 'فال ایرج میرزا');
      expect(card.footer, 'فقط برای بزرگسالان و سرگرمی');
      expect(h.shared, isEmpty);
    });

    testWidgets('when no picture can be made the text is shared', (
      tester,
    ) async {
      final h = _harness()..captureFails = true;
      await _pump(tester, h);
      await tapVisible(tester, find.byKey(_share));
      expect(h.sharedImages, isEmpty);
      expect(h.shared, hasLength(1));
      expect(h.shared.single, startsWith('فال ایرج میرزا'));
    });

    test('a card holds at most 12 couplets, then «…»', () {
      final cut = irajShareBlocks(_longPoem());
      expect(cut.blocks, hasLength(irajShareMaxBlocks));
      expect(cut.more, isTrue);
      expect(irajShareText(heading: 'h', poem: _longPoem()), endsWith('…'));
      final whole = irajShareBlocks(_poem());
      expect(whole.more, isFalse);
      expect(irajShareText(heading: 'h', poem: _poem()), isNot(endsWith('…')));
    });

    testWidgets('the card shows «…» only for a longer poem', (tester) async {
      Future<void> pumpCard(IrajPoem poem) => tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: IrajShareCard(poem: poem, heading: 'h', footer: 'f'),
            ),
          ),
        ),
      );
      await pumpCard(_longPoem());
      expect(find.byKey(const Key('iraj-more')), findsOneWidget);
      expect(find.text('سطر آزمایشی شمارهٔ 23'), findsOneWidget);
      expect(find.text('سطر آزمایشی شمارهٔ 24'), findsNothing);
      await pumpCard(_poem());
      expect(find.byKey(const Key('iraj-more')), findsNothing);
    });
  });

  group('the Hafez | Iraj selector follows fal_iraj', () {
    Future<void> pumpHafez(WidgetTester tester, String? state) => pumpFal(
      tester,
      state == null ? _Harness(FakeGamesRepository()) : _harness(falIraj: state),
      home: const FalScreen(),
    );

    testWidgets('open: it moves to the Iraj fal', (tester) async {
      await pumpHafez(tester, 'open');
      await tester.tap(find.byKey(const Key('fal-author-iraj')));
      await tester.pumpAndSettle();
      expect(find.text('iraj-opened'), findsOneWidget);
    });

    testWidgets('locked: adults only', (tester) async {
      await pumpHafez(tester, 'locked');
      expect(
        find.descendant(
          of: find.byKey(const Key('fal-iraj-badge')),
          matching: find.byIcon(Icons.lock_outline),
        ),
        findsOneWidget,
      );
      await tester.tap(find.byKey(const Key('fal-author-iraj')));
      await tester.pump();
      expect(
        find.text('فال ایرج میرزا فقط برای بزرگسالان است'),
        findsOneWidget,
      );
    });

    testWidgets('unavailable, and a server that never says: soon', (
      tester,
    ) async {
      for (final state in ['unavailable', null]) {
        await pumpHafez(tester, state);
        await tester.tap(find.byKey(const Key('fal-author-iraj')));
        await tester.pump();
        expect(find.text('فال ایرج میرزا به‌زودی'), findsOneWidget);
        await tester.pumpWidget(const SizedBox());
      }
    });

    testWidgets('on the Iraj screen «حافظ» goes back to the Hafez fal', (
      tester,
    ) async {
      await _pump(tester, _harness());
      await tester.tap(find.byKey(const Key('fal-author-hafez')));
      await tester.pumpAndSettle();
      expect(find.text('fal-opened'), findsOneWidget);
    });
  });
}
