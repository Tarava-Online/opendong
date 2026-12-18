import 'dart:io';
import 'dart:math';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/fal/fal_access.dart';
import 'package:dongino/features/fal/fal_frame.dart';
import 'package:dongino/features/fal/fal_providers.dart';
import 'package:dongino/features/fal/fal_share.dart';
import 'package:dongino/features/fal/fal_screen.dart';
import 'package:dongino/features/fal/hafez.dart';
import 'package:dongino/features/groups/group_services.dart';
import 'package:dongino/games/games_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:dongino/router/app_router.dart';
import 'package:dongino/storage/secure_key_value_store.dart';
import 'package:dongino/theme/app_skin.dart';
import 'package:dongino/theme/app_theme.dart';
import 'package:dongino/theme/remote_skin.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';

import '../games/games_fixtures.dart';
import '../helpers/billing.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';

/// [count] short poems; poem `i` has the number `10 * i + 3`.
List<FalPoem> samplePoems([int count = 3]) => [
  for (var i = 1; i <= count; i++)
    FalPoem(
      id: 'hafez-$i',
      number: 10 * i + 3,
      verses: [
        (first: 'مصرع نخست $i الف', second: 'مصرع دوم $i الف'),
        (first: 'مصرع نخست $i ب', second: 'مصرع دوم $i ب'),
      ],
      meaning: 'برداشت شمارهٔ $i برای آزمون. جملهٔ دوم هم هست.',
    ),
];

/// A poem with every new key: the summary, a meaning per verse (the first by
/// an AI, the second by users) and the page on Ganjoor.
FalPoem richPoem({bool summaryByAi = true}) => FalPoem(
  id: 'hafez-rich',
  number: 7,
  verses: [
    (first: 'مصرع نخست ر الف', second: 'مصرع دوم ر الف'),
    (first: 'مصرع نخست ر ب', second: 'مصرع دوم ر ب'),
  ],
  meaning: 'برداشت برای آزمون. جملهٔ دوم.',
  summary: 'خلاصهٔ معنی غزل برای آزمون.',
  summaryByAi: summaryByAi,
  coupletMeanings: ['معنی بیت اول', 'معنی بیت دوم'],
  coupletsByAi: [true, false],
  sourceUrl: '/hafez/ghazal/sh7',
);

/// A long ghazal with long hemistichs, to look for overflow.
FalPoem longPoem() => FalPoem(
  id: 'hafez-long',
  number: 495,
  verses: [
    for (var i = 0; i < 14; i++)
      (
        first: 'ای که مهجوری عشاق روا می‌داری، دل ببردی و بحل کردمت ای جان $i',
        second: 'تشنهٔ بادیه را هم به زلالی دریاب، به امیدی که در این ره $i',
      ),
  ],
  meaning:
      'این یک برداشت طولانی‌تر است که چند بار به خط بعد می‌رود و جا می‌گیرد. '
      'متن را برای آزمون بلند نوشته‌ایم تا اگر جایی سرریز شود پیدا شود.',
);

/// The poems of the asset file, read from disk (the bundle itself is checked
/// in hafez_test.dart).
List<FalPoem> realBook() =>
    parseHafez(File('assets/fal/hafez.json').readAsStringSync());

/// A store whose every call fails.
class ThrowingKeyValueStore implements SecureKeyValueStore {
  @override
  Future<String?> read(String key) => throw Exception('storage');

  @override
  Future<void> write(String key, String value) => throw Exception('storage');

  @override
  Future<void> delete(String key) => throw Exception('storage');

  @override
  Future<Set<String>> keyNames() => throw Exception('storage');
}

/// Everything the fal screen reaches, replaced.
class FalHarness {
  FalHarness({
    List<FalPoem>? poems,
    SecureKeyValueStore? kv,
    this.access = FalAccess.open,
    this.seed = 1,
    this.giftEntry = false,
    this.bundled = false,
    this.pendingAccess,
    FakeGamesRepository? gamesRepo,
    this.auth,
  }) : poems = poems ?? samplePoems(),
       kv = kv ?? MemoryKeyValueStore(),
       gamesRepo = gamesRepo ?? FakeGamesRepository();

  /// The games server: its catalog says what `fal_iraj` is.
  final FakeGamesRepository gamesRepo;

  /// The signed-in account; a plain signed-in one by default.
  final AuthController Function()? auth;

  final List<FalPoem> poems;
  final SecureKeyValueStore kv;
  final FalAccess access;
  final int seed;
  final bool giftEntry;

  /// Use the real book (the asset file) instead of [poems].
  final bool bundled;

  /// When set, the right to open is not known until this completes.
  final Future<FalAccess>? pendingAccess;

  /// The people request answers with an error.
  bool peopleFail = false;

  final billing = BillingFakes();
  final shared = <String>[];

  /// The pictures handed to the share sheet, with the text sent along.
  final sharedImages = <({Uint8List png, String text})>[];

  /// Making the picture fails; the text is shared instead.
  bool captureFails = false;

  /// The share sheet refuses the picture.
  bool imageShareFails = false;

  /// The cards that were asked to be drawn.
  final cards = <Widget>[];
  final opened = <Uri>[];

  static final fakePng = Uint8List.fromList([137, 80, 78, 71, 1, 2, 3]);

  late final adapter = FakeAdapter((r) {
    if (r.path == '/v1/groups/g1/people') {
      return peopleFail
          ? errorBody(500, 'server_error')
          : jsonBody(200, twoHouseholds());
    }
    return errorBody(404, 'not_found');
  });

  List<Override> get overrides => [
    falPoemsProvider.overrideWith((ref) => bundled ? realBook() : poems),
    falAccessProvider.overrideWith(
      (ref) => pendingAccess ?? Future.value(access),
    ),
    secureKeyValueStoreProvider.overrideWithValue(kv),
    falRandomProvider.overrideWithValue(Random(seed)),
    shareTextProvider.overrideWithValue((text) async => shared.add(text)),
    // The decoded frame never arrives in a widget test: the plain border.
    falFrameProvider.overrideWith(
      (ref) => Future<ui.Image>.error(StateError('no picture in tests')),
    ),
    falCaptureProvider.overrideWithValue((context, card) async {
      cards.add(card);
      if (captureFails) throw StateError('no picture');
      return fakePng;
    }),
    shareImageProvider.overrideWithValue((png, text) async {
      if (imageShareFails) throw Exception('share');
      sharedImages.add((png: png, text: text));
    }),
    openLinkProvider.overrideWithValue((uri) async {
      opened.add(uri);
      return true;
    }),
    currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
    // The selector reads the games catalog (`fal_iraj`): by default a server
    // that does not say, so the adult fal is "coming soon".
    authControllerProvider.overrideWith(auth ?? SignedInAuthController.new),
    gamesRepositoryProvider.overrideWithValue(gamesRepo),
    groupsApiProvider.overrideWithValue(GroupsApi(fakeDio(adapter))),
    billingClientProvider.overrideWithValue(billing.client),
    giftEntryProvider('g1').overrideWithValue(giftEntry),
  ];
}

/// Pumps [home] (the fal screen by default) in the themed, localised (fa,
/// RTL) app with a router that stands in for the screens it opens.
Future<void> pumpFal(
  WidgetTester tester,
  FalHarness harness, {
  Widget? home,
  Size size = const Size(360, 640),
  double textScale = 1.0,
  bool reduceMotion = false,
  Brightness brightness = Brightness.light,
  AppSkin skin = AppSkin.classic,
  RemoteSkin? remote,
  bool settle = true,
}) async {
  tester.view.physicalSize = size * 3;
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  final router = GoRouter(
    routes: [
      GoRoute(path: '/', builder: (context, state) => home ?? const FalScreen()),
      for (final entry in {
        AppRoutes.profileBilling: 'billing-opened',
        AppRoutes.groupGift: 'gift-opened',
        AppRoutes.groupFal: 'fal-opened',
        AppRoutes.groupFalIraj: 'iraj-opened',
      }.entries)
        GoRoute(
          path: entry.key,
          builder: (context, state) => Scaffold(body: Text(entry.value)),
        ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: harness.overrides,
      child: MaterialApp.router(
        routerConfig: router,
        theme: AppTheme.lightFor(skin, remote),
        darkTheme: AppTheme.darkFor(skin, remote),
        themeMode: brightness == Brightness.dark
            ? ThemeMode.dark
            : ThemeMode.light,
        locale: const Locale('fa'),
        supportedLocales: AppLocalizations.supportedLocales,
        localizationsDelegates: const [
          AppLocalizations.delegate,
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(
            textScaler: TextScaler.linear(textScale),
            disableAnimations: reduceMotion,
          ),
          child: child!,
        ),
      ),
    ),
  );
  if (settle) {
    await tester.pumpAndSettle();
  } else {
    await tester.pump();
  }
}

/// Lets the async work of one tap (storage, a state change) run.
Future<void> settleMicrotasks(WidgetTester tester) async {
  await tester.pump();
  await tester.pump();
}

Future<void> tapDraw(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('fal-draw')));
  await tester.pumpAndSettle();
}

Future<void> tapNew(WidgetTester tester) async {
  await tapVisible(tester, find.byKey(const Key('fal-new')));
}

/// Scrolls [finder] into view (the buttons are under the readings), taps it
/// and lets the screen settle.
Future<void> tapVisible(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pumpAndSettle();
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

/// The heading of the poem on the page, as text.
String poemHeading(WidgetTester tester) =>
    tester.widget<Text>(find.byKey(const Key('fal-poem-number'))).data!;
