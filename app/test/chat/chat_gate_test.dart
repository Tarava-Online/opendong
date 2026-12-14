import 'package:chat_kit/chat_kit.dart';
import 'package:dio/dio.dart' show ResponseBody;
import 'package:dongino/api/api_error.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/chat/chat_providers.dart';
import 'package:dongino/features/billing/purchase_screen.dart';
import 'package:dongino/features/chat/event_chat_screen.dart';
import 'package:dongino/features/groups/gift_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';
import '../helpers/chat.dart';
import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/gifts.dart';
import '../helpers/test_app.dart';

const _c = '/v1/groups/g1/chats/event/e1';

class _NoSocket implements ChatSocketFactory {
  @override
  Future<ChatSocket> open() => Future<ChatSocket>.error(StateError('offline'));
}

/// The chat of event `e1` as the server answers it under the gating of
/// ADR-0011 (a fake chat repository: state, messages and members only).
class _Server {
  _Server({this.reason, this.organizer = 'p1', this.members});

  /// The `read_only_reason`; null = the user may post.
  String? reason;
  String organizer;

  /// The members list as the server returns it.
  List<Map<String, Object?>>? members;

  /// Set by a test to turn the state into "may post".
  bool Function()? opened;

  /// The group's gift; null = a server without the route.
  Map<String, Object?>? gift;

  int stateReads = 0;
  final writes = <RecordedRequest>[];

  bool get canPost => (opened?.call() ?? false) || reason == null;

  ResponseBody handle(RecordedRequest r) {
    if (r.path == '/v1/groups/g1/events/e1') {
      return jsonBody(200, eventJson(organizer: organizer));
    }
    if (r.path == '/v1/groups/g1/gift' && gift != null) {
      if (r.method == 'POST') {
        gift = giftStateJson(gift: giftJson(used: 0));
        reason = null;
      }
      return jsonBody(r.method == 'POST' ? 201 : 200, gift);
    }
    if (!r.path.startsWith(_c)) return jsonBody(204, null);
    final rest = r.path.substring(_c.length);
    if (r.method != 'GET') writes.add(r);
    switch ((r.method, rest)) {
      case ('GET', ''):
        stateReads++;
        return jsonBody(
          200,
          chatStateJson(
            canPost: canPost,
            readOnlyReason: canPost ? null : reason,
            lastSeq: 1,
            rev: 1,
          ),
        );
      case ('GET', '/messages'):
        return jsonBody(
          200,
          chatPageJson([chatMessageJson(body: 'چای آماده است')], rev: 1),
        );
      case ('GET', '/members'):
        return jsonBody(200, members ?? chatMembersJson());
      case ('GET', '/changes'):
        return jsonBody(200, chatChangesJson(rev: 1));
    }
    return jsonBody(204, null);
  }
}

Future<void> _open(
  WidgetTester tester,
  _Server server,
  BillingFakes billing, {
  bool withPurchaseRoute = false,
  bool giftCodes = true,
}) async {
  final adapter = FakeAdapter(server.handle);
  await pumpScreen(
    tester,
    Builder(
      builder: (context) => EventChatScreen(
        eventId: 'e1',
        title: 'سفر شمال',
        onOpenPurchase: withPurchaseRoute
            ? () => Navigator.of(context).push(
                MaterialPageRoute<void>(builder: (_) => const PurchaseScreen()),
              )
            : () {},
        onOpenGift: () => Navigator.of(context).push(
          MaterialPageRoute<void>(builder: (_) => const GiftScreen()),
        ),
      ),
    ),
    overrides: [
      ...fakeBackendOverrides(adapter),
      ...billing.overrides,
      giftCodesOfferedProvider.overrideWithValue(giftCodes),
      chatSocketFactoryProvider.overrideWithValue(_NoSocket()),
      chatStoreProvider.overrideWithValue(MemoryChatStore()),
    ],
  );
  await tester.pump(const Duration(milliseconds: 100));
  await tester.pumpAndSettle();
}

Future<void> _close(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(seconds: 1));
}

const _gate = Key('chat-gate');
const _unlock = Key('chat-gate-unlock');
const _composer = Key('composer-field');

void main() {
  testWidgets('opens the purchase screen once, only for who may buy', (
    tester,
  ) async {
    for (final (reason, organizer, mayBuy) in [
      ('locked', 'p1', true),
      ('not_paid', 'p2', true),
      ('locked', 'p2', false),
    ]) {
      final server = _Server(reason: reason, organizer: organizer);
      await _open(tester, server, BillingFakes(), withPurchaseRoute: true);
      expect(
        find.byType(PurchaseScreen),
        mayBuy ? findsOneWidget : findsNothing,
        reason: '$reason $organizer',
      );
      if (mayBuy) {
        await tester.tap(find.byType(BackButton));
        await tester.pumpAndSettle();
        // Back on the chat, which stays readable; no second jump.
        expect(find.byType(PurchaseScreen), findsNothing);
        expect(find.text('چای آماده است'), findsOneWidget);
      }
      await _close(tester);
    }
  });

  testWidgets('locked, organizer: unlock card with the store price', (
    tester,
  ) async {
    final server = _Server(reason: 'locked');
    await _open(tester, server, BillingFakes());
    expect(find.byKey(_gate), findsOneWidget);
    expect(find.text('چت این رویداد قفل است'), findsOneWidget);
    expect(find.textContaining('چت این رویداد برای همهٔ اعضا باز می‌شود'),
        findsOneWidget);
    // The price is the store's text, not written in the app.
    expect(find.text('باز کردن چت (۱۳۵٬۰۰۰ تومان)'), findsOneWidget);
    // History stays readable, there is no composer.
    expect(find.text('چای آماده است'), findsOneWidget);
    expect(find.byKey(_composer), findsNothing);
    await _close(tester);
  });

  testWidgets('locked, member: waits for the organizer, no buy button', (
    tester,
  ) async {
    final server = _Server(reason: 'locked', organizer: 'p2');
    await _open(tester, server, BillingFakes());
    expect(find.byKey(_gate), findsOneWidget);
    expect(find.textContaining('برگزارکننده هنوز چت'), findsOneWidget);
    expect(find.byKey(_unlock), findsNothing);
    expect(find.byKey(_composer), findsNothing);
    await _close(tester);
  });

  testWidgets('not_paid: history visible, notice and the same unlock action', (
    tester,
  ) async {
    final server = _Server(reason: 'not_paid', organizer: 'p2');
    final billing = BillingFakes();
    await _open(tester, server, billing);
    expect(find.text('چای آماده است'), findsOneWidget);
    expect(find.textContaining('چت باز است'), findsOneWidget);
    expect(find.byKey(_unlock), findsOneWidget);
    expect(find.text('باز کردن چت (۱۳۵٬۰۰۰ تومان)'), findsOneWidget);
    // No composer, so nothing can be sent and no error can be shown.
    expect(find.byKey(_composer), findsNothing);
    expect(find.byKey(const Key('composer-send')), findsNothing);
    expect(server.writes, isEmpty);
    await _close(tester);
  });

  testWidgets('a purchase reloads the chat without leaving the screen', (
    tester,
  ) async {
    final server = _Server(reason: 'not_paid', organizer: 'p2');
    final billing = BillingFakes();
    server.opened = () => billing.api.binds.isNotEmpty;
    await _open(tester, server, billing, withPurchaseRoute: true);
    final before = server.stateReads;
    // The purchase screen opened by itself, over the chat.
    expect(find.byType(PurchaseScreen), findsOneWidget);
    await tester.tap(find.text('خرید (۱۳۵٬۰۰۰ تومان)'));
    await tester.pumpAndSettle();
    expect(billing.api.binds, hasLength(1));

    // The chat underneath reloaded by itself.
    expect(server.stateReads, greaterThan(before));
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();
    expect(find.byType(PurchaseScreen), findsNothing);
    expect(find.byType(EventChatScreen), findsOneWidget);
    expect(find.byKey(_gate), findsNothing);
    expect(find.byKey(_composer), findsOneWidget);
    await _close(tester);
  });

  testWidgets('a purchase the server has not confirmed reads as checking', (
    tester,
  ) async {
    final server = _Server(reason: 'not_paid', organizer: 'p2');
    final billing = BillingFakes();
    billing.api.bindErrors.add(
      const ApiException(ApiErrorCode.billingUnavailable, statusCode: 503),
    );
    await _open(tester, server, billing, withPurchaseRoute: true);

    await tester.tap(find.text('خرید (۱۳۵٬۰۰۰ تومان)'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('chat-gate-text')), findsOneWidget);
    expect(find.textContaining('در حال بررسی خرید'), findsOneWidget);
    // Not a failure: neither the purchase screen's error texts nor any
    // error colour of the gate.
    expect(find.textContaining('انجام نشد'), findsNothing);
    expect(find.textContaining('تأیید شود'), findsNothing);
    expect(find.byKey(_unlock), findsNothing);
    // Checking again confirms it.
    await tester.tap(find.byKey(const Key('chat-gate-check')));
    await tester.pumpAndSettle();
    expect(billing.api.binds, hasLength(2));
    await _close(tester);
  });

  testWidgets('foss: no unlock action, the text names the Bazaar version', (
    tester,
  ) async {
    final server = _Server(reason: 'locked');
    final billing = BillingFakes(client: FakeBillingClient()..supported = false);
    await _open(tester, server, billing);
    expect(find.byKey(_unlock), findsNothing);
    expect(find.textContaining('نسخهٔ کافه‌بازار'), findsOneWidget);
    expect(find.byKey(_composer), findsNothing);
    await _close(tester);
  });

  testWidgets('any member opens the chat with a gift code, no restart', (
    tester,
  ) async {
    for (final reason in ['locked', 'not_paid']) {
      final server = _Server(reason: reason, organizer: 'p2')
        ..gift = giftStateJson(canRedeem: true);
      final billing = BillingFakes(
        client: FakeBillingClient()..supported = false,
      );
      await _open(tester, server, billing);
      expect(find.byKey(_composer), findsNothing);
      await tester.tap(find.byKey(const Key('chat-gate-gift')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextFormField), 'yalda');
      await tester.tap(find.byKey(const Key('gift-submit')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('gift-result')), findsOneWidget);

      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      expect(find.byKey(_gate), findsNothing, reason: reason);
      expect(find.byKey(_composer), findsOneWidget, reason: reason);
      await _close(tester);
    }
  });

  testWidgets('no gift entry in the Bazaar build or when no code is open', (
    tester,
  ) async {
    for (final (codes, open) in [(false, true), (true, false)]) {
      final server = _Server(reason: 'locked', organizer: 'p2')
        ..gift = giftStateJson(canRedeem: open);
      await _open(tester, server, BillingFakes(), giftCodes: codes);
      expect(find.byKey(_gate), findsOneWidget);
      expect(find.byKey(const Key('chat-gate-gift')), findsNothing);
      await _close(tester);
    }
  });

  testWidgets('foss with the server not enforcing: the chat works as before', (
    tester,
  ) async {
    final server = _Server();
    final billing = BillingFakes(client: FakeBillingClient()..supported = false);
    await _open(tester, server, billing);
    expect(find.byKey(_gate), findsNothing);
    expect(find.byKey(_composer), findsOneWidget);
    await _close(tester);
  });

  testWidgets('a reason the app does not know is locked and read-only', (
    tester,
  ) async {
    final server = _Server(reason: 'something_new', organizer: 'p2');
    await _open(tester, server, BillingFakes());
    expect(find.byKey(_gate), findsOneWidget);
    expect(find.text('چت این رویداد قفل است'), findsOneWidget);
    expect(find.byKey(_unlock), findsNothing);
    expect(find.byKey(_composer), findsNothing);
    expect(find.text('چای آماده است'), findsOneWidget);
    await _close(tester);
  });

  testWidgets('draft and cancelled keep the kit banner, no unlock card', (
    tester,
  ) async {
    final server = _Server(reason: 'draft');
    await _open(tester, server, BillingFakes());
    expect(find.byKey(_gate), findsNothing);
    expect(find.byKey(const Key('composer-readonly')), findsOneWidget);
    await _close(tester);
  });

  testWidgets('the member list is shown as the server returns it', (
    tester,
  ) async {
    // The server leaves out whoever it hides; the app counts what it gets.
    final server = _Server(
      reason: 'not_paid',
      organizer: 'p2',
      members: [
        {'user_id': chatMeId, 'name': 'علی', 'can_post': true},
      ],
    );
    await _open(tester, server, BillingFakes());
    expect(find.text('۱ عضو'), findsOneWidget);
    await _close(tester);
  });
}
