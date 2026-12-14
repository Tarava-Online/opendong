import 'package:dongino/api/api_error.dart';
import 'package:dongino/billing/gift_api.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/config/app_config.dart';
import 'package:dongino/features/auth/auth_error_text.dart';
import 'package:dongino/features/groups/gift_screen.dart';
import 'package:dongino/l10n/gen/app_localizations_en.dart';
import 'package:dongino/l10n/gen/app_localizations_fa.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/gifts.dart';
import '../helpers/groups.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _path = '/v1/groups/g1/gift';
const _entry = Key('gift-entry');
const _running = Key('gift-running');
const _submit = Key('gift-submit');

/// The gift route of group `g1`; the rest of the app is [GroupsFakes].
class _Server {
  _Server({this.canRedeem = true, this.gift});

  bool canRedeem;
  Map<String, Object?>? gift;

  /// Refuses the code: status and error.
  (int, String)? refuse;

  /// An older server: FastAPI's own 404.
  bool missing = false;

  late final fakes = GroupsFakes((r) {
    if (r.path != _path) return null;
    if (missing) return jsonBody(404, {'detail': 'Not Found'});
    if (r.method == 'POST') {
      final refused = refuse;
      if (refused != null) return errorBody(refused.$1, refused.$2);
      canRedeem = false;
      gift = giftJson(used: 0);
      return jsonBody(201, giftStateJson(gift: gift));
    }
    return jsonBody(200, giftStateJson(canRedeem: canRedeem, gift: gift));
  });

  Future<void> openGroup(WidgetTester tester, {bool offered = true}) async {
    await pumpApp(
      tester,
      overrides: [
        ...fakes.overrides,
        giftCodesOfferedProvider.overrideWithValue(offered),
      ],
    );
    await openGroupScreen(tester);
  }
}

Future<void> _send(WidgetTester tester, String code) async {
  await tester.enterText(
    find.descendant(
      of: find.byKey(const Key('gift-code')),
      matching: find.byType(TextFormField),
    ),
    code,
  );
  await tapVisible(tester, find.byKey(_submit));
}

void main() {
  setUpAll(loadAppFonts);

  test('the code field is in every build but the Cafe Bazaar one', () {
    bool offered(String? flavor, String billing) =>
        AppConfig.giftCodesOfferedFor(flavor: flavor, billing: billing);
    expect(offered('foss', ''), isTrue);
    expect(offered('play', ''), isTrue);
    expect(offered(null, ''), isTrue);
    expect(offered('bazaar', 'bazaar'), isFalse);
    // One mark of the Bazaar build is enough.
    expect(offered('bazaar', ''), isFalse);
    expect(offered('foss', 'bazaar'), isFalse);
  });

  test('the state is read, also after the end of the gift', () {
    final none = GroupGiftState.fromJson(giftStateJson(canRedeem: true));
    expect((none.canRedeem, none.gift, none.running), (true, null, null));
    final running = GroupGiftState.fromJson(giftStateJson(gift: giftJson()));
    expect(running.running!.photosLeft, 17);
    expect(running.running!.full, isFalse);
    expect(running.running!.validUntil, DateTime.utc(2027, 1, 22, 12));
    final ended = GroupGiftState.fromJson(
      giftStateJson(gift: giftJson(active: false)),
    );
    expect((ended.gift != null, ended.running), (true, null));
    // Either limit ends the room, and a lowered one never goes below zero.
    expect(GroupGift.fromJson(giftJson(used: 25)).photosLeft, 0);
    expect(GroupGift.fromJson(giftJson(used: 25)).full, isTrue);
    expect(GroupGift.fromJson(giftJson(bytesUsed: 31457280)).full, isTrue);
  });

  test('every refusal has its own text in both languages', () {
    const codes = {
      'invalid_gift_code': ('این کد درست نیست یا مهلتش تمام شده است', 'This code is wrong or no longer valid'),
      'gift_used_up': ('ظرفیت این کد پر شده است', 'This code has been used by the maximum number of groups'),
      'gift_account_used': ('این کد را قبلاً برای گروه دیگری ثبت کرده‌ای', 'You already used this code for another group'),
      'gift_group_used': ('این کد قبلاً برای این گروه ثبت شده است', 'This code was already used for this group'),
      'gift_active': ('گروه همین حالا یک هدیهٔ فعال دارد', 'The group already has a running gift'),
      'gift_photos_only': ('با هدیهٔ گروه فقط عکس می‌توانی بفرستی', 'With the group gift you can send photos only'),
      'gift_full': ('جای عکس‌های هدیه پر شده است', 'There is no room left for photos of the gift'),
      'email_not_verified': ('اول ایمیلت را تأیید کن: پروفایل، بخش امنیت', 'Verify your email first: Profile, Security'),
      'rate_limited': ('تلاش‌های زیاد؛ کمی بعد دوباره امتحان کن', null),
    };
    for (final MapEntry(key: wire, value: (fa, en)) in codes.entries) {
      final error = ApiException(ApiErrorCode.fromWire(wire));
      expect(authErrorText(AppLocalizationsFa(), error), fa, reason: wire);
      if (en != null) {
        expect(authErrorText(AppLocalizationsEn(), error), en, reason: wire);
      }
    }
  });

  testWidgets('a member uses a code and the group page shows the gift', (
    tester,
  ) async {
    final server = _Server();
    await server.openGroup(tester);
    expect(find.byKey(_running), findsNothing);
    await tapVisible(tester, find.byKey(_entry));

    expect(find.byType(GiftScreen), findsOneWidget);
    expect(find.textContaining('رفقای کوه'), findsWidgets);
    // Nothing is promised in numbers before the server has said them.
    expect(find.textContaining(RegExp('[0-9۰-۹]')), findsNothing);
    // An empty field sends nothing.
    await tapVisible(tester, find.byKey(_submit));
    expect(server.fakes.writes, isEmpty);

    await _send(tester, ' یلدا ');
    expect(server.fakes.writes.single.body, {'code': 'یلدا'});
    expect(find.byKey(const Key('gift-result')), findsOneWidget);
    expect(find.textContaining('۲ بهمن ۱۴۰۵'), findsOneWidget);
    expect(find.text('۲۰ عکس از ۲۰ عکس باقی مانده'), findsOneWidget);
    expect(find.byKey(_submit), findsNothing);

    // The page underneath knows it without a restart.
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();
    expect(find.byKey(_running), findsOneWidget);
    expect(find.byKey(_entry), findsNothing);
  });

  testWidgets('a refused code is explained and can be corrected', (
    tester,
  ) async {
    final server = _Server()..refuse = (404, 'invalid_gift_code');
    await server.openGroup(tester);
    await tapVisible(tester, find.byKey(_entry));
    await _send(tester, 'wrong');
    expect(find.textContaining('این کد درست نیست'), findsOneWidget);

    server.refuse = null;
    await _send(tester, 'yalda');
    expect(find.textContaining('این کد درست نیست'), findsNothing);
    expect(find.byKey(const Key('gift-result')), findsOneWidget);
  });

  testWidgets('no entry where no code can be used', (tester) async {
    await _Server(canRedeem: false).openGroup(tester);
    expect(find.byKey(_entry), findsNothing);
    expect(find.byKey(_running), findsNothing);
  });

  testWidgets('no entry after the gift has ended and codes are closed', (
    tester,
  ) async {
    await _Server(
      canRedeem: false,
      gift: giftJson(active: false),
    ).openGroup(tester);
    expect(find.byKey(_running), findsNothing);
  });

  testWidgets('the Bazaar build hides the entry', (tester) async {
    await _Server().openGroup(tester, offered: false);
    expect(find.byKey(_entry), findsNothing);
  });

  testWidgets('the Bazaar build shows a running gift', (tester) async {
    await _Server(
      canRedeem: false,
      gift: giftJson(),
    ).openGroup(tester, offered: false);
    expect(find.byKey(_running), findsOneWidget);
    expect(find.text('۱۷ عکس از ۲۰ عکس باقی مانده'), findsOneWidget);
  });

  testWidgets('an older server shows nothing and no error', (tester) async {
    final server = _Server()..missing = true;
    await server.openGroup(tester);
    expect(server.fakes.adapter.count(_path), 1);
    expect(find.byKey(_entry), findsNothing);
    expect(find.byKey(_running), findsNothing);
    expect(find.byKey(const Key('person-p1')), findsOneWidget);
  });
}
