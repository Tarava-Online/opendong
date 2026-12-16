import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/features/groups/group_services.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:dongino/features/settlement/settlement_screen.dart';
import 'package:dongino/ledger/ledger_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/ledger.dart';
import '../helpers/test_app.dart';

/// A fake ledger server: the caller is Ali (p1), admin of g1.
class _Server {
  Map<String, Object?> balance = myBalanceJson(balance: -340000, deposit: 100000, waiting: 2);
  Map<String, Object?> settlement = mySettlementJson();
  Map<String, Object?> fund = fundJson(account: paymentAccountJson());
  List<Map<String, Object?>> transfers = [];
  List<Map<String, Object?>> debts = [];
  List<Map<String, Object?>> entries = [ledgerLineJson()];
  String? entriesNext;
  List<Map<String, Object?>> moreEntries = [];
  bool peopleFail = false;

  /// The events of the group that are not finalized (`phase=active|past`).
  List<Map<String, Object?>> events = [];

  /// Answers to POSTs; null means a 201 with the created object.
  int failNetworkTimes = 0;
  ResponseBody? postAnswer;
  final adapterLog = <RecordedRequest>[];

  FakeHandler get handler => (r) {
    adapterLog.add(r);
    final key = '${r.method} ${r.path}';
    if (r.method == 'POST') {
      if (failNetworkTimes > 0) {
        failNetworkTimes--;
        throw DioException.connectionError(
          requestOptions: RequestOptions(path: r.path),
          reason: 'offline',
        );
      }
      final answer = postAnswer;
      if (answer != null) return answer;
      if (r.path.endsWith('/transfers')) return jsonBody(201, transferJson());
      if (r.path.endsWith('/debts')) return jsonBody(201, debtJson());
      if (r.path.endsWith('/confirm')) {
        return jsonBody(200, transferJson(status: 'confirmed'));
      }
      if (r.path.endsWith('/reject')) {
        return jsonBody(200, transferJson(status: 'rejected'));
      }
      if (r.path.endsWith('/cancel')) {
        return jsonBody(200, transferJson(status: 'cancelled'));
      }
      return jsonBody(200, debtJson(status: 'confirmed'));
    }
    return switch (key) {
      'GET /v1/groups/g1/people' =>
        peopleFail ? errorBody(503, 'unavailable') : jsonBody(200, twoHouseholds()),
      'GET /v1/groups/g1/ledger/me' => jsonBody(200, balance),
      'GET /v1/groups/g1/settlement' => jsonBody(200, settlement),
      'GET /v1/groups/g1/fund' => jsonBody(200, fund),
      'GET /v1/groups/g1/events' => jsonBody(200, events),
      'GET /v1/groups/g1/ledger/me/statement' ||
      'GET /v1/groups/g1/fund/statement' => ResponseBody.fromBytes(
        [0x25, 0x50, 0x44, 0x46],
        200,
        headers: {
          Headers.contentTypeHeader: ['application/pdf'],
        },
      ),
      'GET /v1/groups/g1/transfers' => jsonBody(200, _byStatus(transfers, r)),
      'GET /v1/groups/g1/debts' => jsonBody(200, _byStatus(debts, r)),
      'GET /v1/groups/g1/ledger/me/entries' =>
        r.uri.queryParameters.containsKey('cursor')
            ? jsonBody(200, moreEntries)
            : jsonBody(
                200,
                entries,
                // No header on the last page, as the server does.
                headers: {
                  if (entriesNext case final next?) 'next-cursor': [next],
                },
              ),
      _ => errorBody(500, 'unexpected $key'),
    };
  };

  /// What the real API does with `?status=`.
  static List<Map<String, Object?>> _byStatus(
    List<Map<String, Object?>> rows,
    RecordedRequest r,
  ) {
    final status = r.uri.queryParameters['status'];
    return status == null
        ? rows
        : [
            for (final row in rows)
              if (row['status'] == status) row,
          ];
  }

  List<RecordedRequest> posts(String suffix) => [
    for (final r in adapterLog)
      if (r.method == 'POST' && r.path.endsWith(suffix)) r,
  ];
}

Future<_Server> _open(
  WidgetTester tester,
  _Server server, {
  List<String>? ids,
  List<(String, Uint8List)>? saved,
}) async {
  final adapter = FakeAdapter(server.handler);
  final copied = <String>[];
  var next = 0;
  final overrides = <Override>[
    ...fakeBackendOverrides(adapter),
    authControllerProvider.overrideWith(SignedInAuthController.new),
    copyTextProvider.overrideWithValue((text) async => copied.add(text)),
    if (saved != null)
      saveFileProvider.overrideWithValue((name, bytes) async {
        saved.add((name, bytes));
        return true;
      }),
    if (ids != null) newLedgerIdProvider.overrideWithValue(() => ids[next++ % ids.length]),
  ];
  await pumpScreen(tester, const SettlementScreen(), overrides: overrides);
  tester.view.physicalSize = const Size(1080, 7200);
  await tester.pumpAndSettle();
  return server;
}

Finder _button(Type type, String label) => find.widgetWithText(type, label);

void main() {
  setUpAll(loadAppFonts);

  testWidgets('shows what the caller owes and the card they pay to', (tester) async {
    final server = await _open(tester, _Server());

    expect(find.text('به گروه بدهکاری: ۳۴۰,۰۰۰ تومان'), findsOneWidget);
    expect(find.text('۲ مورد منتظر تأیید توست'), findsOneWidget);
    expect(find.text('سپرده تو: ۱۰۰,۰۰۰ تومان'), findsOneWidget);
    expect(find.text('صندوق‌دار: رضا'), findsOneWidget);
    expect(find.text('تو ← رضا'), findsOneWidget);
    expect(_button(FilledButton, 'ثبت پرداخت'), findsOneWidget);
    // Bank numbers only appear once the user opens the payment.
    expect(find.textContaining('۶۰۳۷'), findsNothing);
    expect(server.adapterLog.every((r) => r.method == 'GET'), isTrue);
  });

  testWidgets('a payment sheet shows the payee account and records the transfer',
      (tester) async {
    final server = await _open(tester, _Server(), ids: ['id-1']);

    await tester.tap(_button(FilledButton, 'ثبت پرداخت'));
    await tester.pumpAndSettle();

    expect(find.text('۶۰۳۷ ۹۹۱۲ ۳۴۵۶ ۷۸۹۰'), findsOneWidget);
    expect(find.text('IR۱۲۰۱۷۰۰۰۰۰۰۰۱۲۳۴۵۶۷۸۹۰۱۲'), findsOneWidget);
    final amount = tester.widget<TextField>(find.widgetWithText(TextField, 'مبلغ (تومان)'));
    expect(amount.controller!.text, '۳۴۰,۰۰۰');

    await tester.enterText(find.widgetWithText(TextField, 'مبلغ (تومان)'), '125000');
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    final sent = server.posts('/transfers').single;
    expect(sent.body, {
      'id': 'id-1',
      'kind': 'payment',
      'amount': 125000,
      'from_person_id': 'p1',
      'to_person_id': 'p2',
    });
    expect(find.text('ثبت شد'), findsOneWidget);
    // The sheet closed and the ledger was read again.
    expect(find.widgetWithText(TextField, 'مبلغ (تومان)'), findsNothing);
    expect(
      server.adapterLog.where((r) => r.path.endsWith('/ledger/me')).length,
      2,
    );
  });

  testWidgets('a retry after a lost answer sends the same id', (tester) async {
    final server = _Server()..failNetworkTimes = 1;
    await _open(tester, server, ids: ['id-1', 'id-2']);

    await tester.tap(_button(FilledButton, 'ثبت پرداخت'));
    await tester.pumpAndSettle();
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    // The sheet stays open for the retry, with the request frozen.
    final amount = find.widgetWithText(TextField, 'مبلغ (تومان)');
    expect(tester.widget<TextField>(amount).enabled, isFalse);
    expect(find.widgetWithText(TextField, 'یادداشت (اختیاری)'), findsOneWidget);
    expect(
      tester.widget<TextField>(find.widgetWithText(TextField, 'یادداشت (اختیاری)')).enabled,
      isFalse,
    );
    expect(find.textContaining('پاسخی نرسید'), findsOneWidget);
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    final posts = server.posts('/transfers');
    expect(posts, hasLength(2));
    expect(posts.first.body, posts.last.body);
    expect((posts.last.body! as Map)['id'], 'id-1');
  });

  testWidgets('a used id means the first try landed: the sheet closes and reloads',
      (tester) async {
    final server = _Server()..postAnswer = errorBody(409, 'id_conflict');
    await _open(tester, server, ids: ['id-1', 'id-2']);
    final before = server.adapterLog.where((r) => r.path.endsWith('/ledger/me')).length;

    await tester.tap(_button(FilledButton, 'ثبت پرداخت'));
    await tester.pumpAndSettle();
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    // Never a second record under a new id.
    expect(server.posts('/transfers'), hasLength(1));
    expect(find.widgetWithText(TextField, 'مبلغ (تومان)'), findsNothing);
    expect(find.text('این مورد قبلاً ثبت شده بود؛ فهرست را ببین'), findsOneWidget);
    expect(
      server.adapterLog.where((r) => r.path.endsWith('/ledger/me')).length,
      greaterThan(before),
    );
  });

  testWidgets('a clear refusal leaves the form editable', (tester) async {
    final server = _Server()..postAnswer = errorBody(409, 'no_custodian');
    await _open(tester, server, ids: ['id-1']);

    await tester.tap(_button(FilledButton, 'ثبت پرداخت'));
    await tester.pumpAndSettle();
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    expect(find.text('این گروه هنوز صندوق‌دار ندارد'), findsOneWidget);
    expect(
      tester.widget<TextField>(find.widgetWithText(TextField, 'مبلغ (تومان)')).enabled,
      isTrue,
    );
    expect(find.textContaining('پاسخی نرسید'), findsNothing);
  });

  testWidgets('an amount outside the contract range is refused before sending',
      (tester) async {
    final server = await _open(tester, _Server());

    await tester.tap(_button(FilledButton, 'ثبت پرداخت'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'مبلغ (تومان)'), '0');
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    expect(find.text('مبلغ باید عددی از ۱ تا ۱,۰۰۰,۰۰۰,۰۰۰,۰۰۰ تومان باشد'), findsOneWidget);
    expect(server.posts('/transfers'), isEmpty);
  });

  testWidgets('a member who is paid records the receipt, with no account shown',
      (tester) async {
    final server = _Server()
      ..settlement = mySettlementJson(
        balance: 340000,
        transfers: [
          settlementTransferJson(
            from: partyJson('member', 'p2'),
            to: partyJson('member', 'p1'),
          ),
        ],
      );
    await _open(tester, server, ids: ['id-9']);

    expect(find.text('رضا ← تو'), findsOneWidget);
    await tester.tap(_button(FilledButton, 'ثبت دریافت'));
    await tester.pumpAndSettle();
    expect(find.text('حساب مقصد'), findsNothing);
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    expect(server.posts('/transfers').single.body, {
      'id': 'id-9',
      'kind': 'payment',
      'amount': 340000,
      'from_person_id': 'p2',
      'to_person_id': 'p1',
    });
  });

  testWidgets('a household transfer comes last, with a note and its own button',
      (tester) async {
    final server = _Server()
      ..settlement = mySettlementJson(
        transfers: [
          settlementTransferJson(amount: 150000, household: true),
          settlementTransferJson(
            from: partyJson('member', 'p2'),
            to: partyJson('member', 'p1'),
          ),
        ],
      );
    await _open(tester, server, ids: ['id-9']);

    final note = find.textContaining('دونگ شما با هم حساب می‌شود');
    expect(note, findsOneWidget);
    expect(
      tester.getTopLeft(find.text('تو ← رضا')).dy,
      greaterThan(tester.getTopLeft(find.text('رضا ← تو')).dy),
    );
    expect(_button(FilledButton, 'ثبت پرداخت'), findsNothing);

    // It is recorded like any other payment.
    await tester.ensureVisible(_button(FilledButton, 'ثبت تسویه'));
    await tester.tap(_button(FilledButton, 'ثبت تسویه'));
    await tester.pumpAndSettle();
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();
    expect(server.posts('/transfers').single.body, {
      'id': 'id-9',
      'kind': 'payment',
      'amount': 150000,
      'from_person_id': 'p1',
      'to_person_id': 'p2',
    });
  });

  testWidgets('who receives inside a household still records a receipt',
      (tester) async {
    final server = _Server()
      ..settlement = mySettlementJson(
        transfers: [
          settlementTransferJson(
            from: partyJson('member', 'p2'),
            to: partyJson('member', 'p1'),
            household: true,
          ),
        ],
      );
    await _open(tester, server);

    expect(_button(FilledButton, 'ثبت دریافت'), findsOneWidget);
    expect(_button(FilledButton, 'ثبت تسویه'), findsNothing);
  });

  testWidgets('the caller saves their own statement as a PDF', (tester) async {
    final saved = <(String, Uint8List)>[];
    await _open(tester, _Server(), saved: saved);

    await tester.tap(find.text('ریز صورتحساب (PDF)'));
    await tester.pumpAndSettle();

    expect(saved, hasLength(1));
    expect(saved.single.$1, matches(r'^dongino-statement-\d{4}-\d{2}-\d{2}\.pdf$'));
    expect(saved.single.$2, [0x25, 0x50, 0x44, 0x46]);
    expect(find.text('فایل صورتحساب ذخیره شد'), findsOneWidget);
    // Not the custodian: no fund statement.
    expect(find.text('صورتحساب صندوق (PDF)'), findsNothing);
  });

  testWidgets('the custodian also gets the fund statement and the deposits',
      (tester) async {
    final saved = <(String, Uint8List)>[];
    final server = _Server()
      ..fund = fundJson(custodian: 'p1', overview: fundOverviewJson());
    await _open(tester, server, saved: saved);

    expect(find.text('سپرده‌ی هر نفر'), findsOneWidget);
    await tester.tap(find.text('صورتحساب صندوق (PDF)'));
    await tester.pumpAndSettle();

    expect(saved.single.$1, startsWith('dongino-fund-statement-'));
    expect(
      server.adapterLog.where((r) => r.path.endsWith('/fund/statement')),
      hasLength(1),
    );
  });

  testWidgets('an event that is not finalized is pointed out', (tester) async {
    final server = _Server()
      ..events = [eventSummaryJson(name: 'کوه توچال', phase: 'past')];
    await _open(tester, server);

    expect(find.text('دورهمی‌های نهایی‌نشده'), findsOneWidget);
    expect(find.text('کوه توچال'), findsOneWidget);
    final asked = server.adapterLog.firstWhere((r) => r.path.endsWith('/events'));
    expect(asked.uri.queryParametersAll['phase'], ['active', 'past']);
  });

  testWidgets('without such events there is no hint', (tester) async {
    await _open(tester, _Server());

    expect(find.text('دورهمی‌های نهایی‌نشده'), findsNothing);
  });

  testWidgets('without a custodian deposits are not offered', (tester) async {
    final server = _Server()..fund = fundJson(custodian: null, myDeposit: 0);
    await _open(tester, server);

    expect(find.text('این گروه صندوق‌دار ندارد؛ سپرده ممکن نیست'), findsOneWidget);
    expect(find.text('افزایش سپرده'), findsNothing);
  });

  testWidgets('a deposit goes to the custodian and shows their account',
      (tester) async {
    final server = await _open(tester, _Server(), ids: ['dep-1']);

    await tester.tap(_button(FilledButton, 'افزایش سپرده'));
    await tester.pumpAndSettle();
    expect(find.text('۶۰۳۷ ۹۹۱۲ ۳۴۵۶ ۷۸۹۰'), findsOneWidget);
    await tester.enterText(find.widgetWithText(TextField, 'مبلغ (تومان)'), '50000');
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    expect(server.posts('/transfers').single.body, {
      'id': 'dep-1',
      'kind': 'deposit',
      'amount': 50000,
      'from_person_id': 'p1',
    });
  });

  testWidgets('the custodian sees the fund and records refunds and deposits',
      (tester) async {
    final server = _Server()
      ..fund = fundJson(custodian: 'p1', overview: fundOverviewJson());
    await _open(tester, server);

    expect(find.text('موجودی صندوق: ۹۰۰,۰۰۰ تومان'), findsOneWidget);
    expect(find.text('آزاد: ۴۰۰,۰۰۰ تومان'), findsOneWidget);
    expect(find.text('دریافت سپرده'), findsOneWidget);
    expect(find.text('بازپرداخت'), findsOneWidget);
    expect(find.text('افزایش سپرده'), findsNothing);
  });

  testWidgets('the offered member can accept or decline; an admin sees withdraw',
      (tester) async {
    final server = _Server()..fund = fundJson(offered: 'p1');
    await _open(tester, server);

    expect(find.text('صندوق‌داری به علی پیشنهاد شده است'), findsOneWidget);
    // The answers are two icons next to the title; their text is the tooltip.
    expect(find.byTooltip('پذیرفتن صندوق‌داری'), findsOneWidget);
    expect(find.byTooltip('رد پیشنهاد'), findsOneWidget);
    expect(find.byTooltip('پس گرفتن پیشنهاد'), findsNothing);
  });

  testWidgets('pending transfers: confirm and reject only when allowed',
      (tester) async {
    final server = _Server()
      ..transfers = [
        transferJson(id: 'in1', from: 'p2', to: 'p1', canConfirm: true, canCancel: false),
        transferJson(id: 'out1', canConfirm: false, canCancel: true),
        transferJson(id: 'old', status: 'confirmed', canCancel: false),
      ];
    await _open(tester, server);

    expect(find.text('منتظر تأیید'), findsOneWidget);
    expect(find.text('تأیید'), findsOneWidget);
    expect(find.text('رد'), findsOneWidget);
    expect(find.text('پس گرفتن'), findsOneWidget);

    await tester.tap(find.text('تأیید'));
    await tester.pumpAndSettle();
    expect(server.posts('/transfers/in1/confirm'), hasLength(1));

    await tester.tap(find.text('پس گرفتن'));
    await tester.pumpAndSettle();
    expect(server.posts('/transfers/out1/cancel'), hasLength(1));
  });

  testWidgets('a refused action shows the reason and reloads', (tester) async {
    final server = _Server()
      ..transfers = [transferJson(id: 'in1', from: 'p2', to: 'p1', canConfirm: true)]
      ..postAnswer = errorBody(409, 'not_pending');
    await _open(tester, server);
    final before = server.adapterLog.where((r) => r.path.endsWith('/transfers')).length;

    await tester.tap(find.text('تأیید'));
    await tester.pumpAndSettle();

    expect(find.text('درباره این مورد قبلاً تصمیم گرفته شده است'), findsOneWidget);
    expect(
      server.adapterLog.where((r) => r.method == 'GET' && r.path.endsWith('/transfers')).length,
      greaterThan(before),
    );
  });

  testWidgets('personal debts: accept and reject for the debtor, withdraw for the creditor',
      (tester) async {
    final server = _Server()
      ..debts = [
        debtJson(id: 'a', debtor: 'p1', creditor: 'p2', createdBy: 'p2', canAccept: true, canCancel: false),
        debtJson(id: 'b', debtor: 'p2', creditor: 'p1', canAccept: false, canCancel: true),
      ];
    await _open(tester, server);

    expect(find.text('بدهی به رضا'), findsOneWidget);
    expect(find.text('طلب از رضا'), findsOneWidget);
    expect(find.text('پذیرفتن'), findsOneWidget);
    await tester.tap(find.text('پذیرفتن'));
    await tester.pumpAndSettle();
    expect(server.posts('/debts/a/accept'), hasLength(1));
  });

  testWidgets('recording a debt sends who owes whom', (tester) async {
    final server = await _open(tester, _Server(), ids: ['debt-1']);

    await tester.tap(find.text('ثبت بدهی یا طلب'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('من طلبکارم'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(DropdownButtonFormField<String>));
    await tester.pumpAndSettle();
    await tester.tap(find.text('رضا').last);
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'مبلغ (تومان)'), '500000');
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    expect(server.posts('/debts').single.body, {
      'id': 'debt-1',
      'debtor_person_id': 'p2',
      'creditor_person_id': 'p1',
      'amount': 500000,
    });
  });

  testWidgets('the history shows more lines on request', (tester) async {
    final server = _Server()
      ..entriesNext = 'c2'
      ..moreEntries = [ledgerLineJson(id: 'l9', kind: 'payment', component: null, event: null, amount: 70000)];
    await _open(tester, server);

    expect(find.text('دورهمی · کوه'), findsOneWidget);
    await tester.tap(find.text('نمایش بیشتر'));
    await tester.pumpAndSettle();

    expect(find.text('پرداخت'), findsWidgets);
    expect(find.text('نمایش بیشتر'), findsNothing);
    expect(
      server.adapterLog
          .where((r) => r.path.endsWith('/entries') && r.uri.queryParameters['cursor'] == 'c2')
          .length,
      1,
    );
  });

  testWidgets('the history names who paid and who received', (tester) async {
    final server = _Server()
      ..entries = [
        ledgerLineJson(
          kind: 'payment',
          component: null,
          event: null,
          parties: {'from_person_id': 'p1', 'to_person_id': 'p2'},
        ),
        ledgerLineJson(
          id: 'l2',
          kind: 'debt',
          component: null,
          event: null,
          parties: {'from_person_id': 'p2', 'to_person_id': 'p1'},
        ),
      ];
    await _open(tester, server);

    expect(find.text('علی ← رضا'), findsOneWidget);
    expect(find.text('بدهکار: رضا · طلبکار: علی'), findsOneWidget);
  });

  testWidgets('the custodian\'s payout sheet shows the member\'s account', (tester) async {
    final server = _Server()
      ..fund = fundJson(custodian: 'p1', overview: fundOverviewJson())
      ..settlement = mySettlementJson(
        balance: 0,
        transfers: [
          settlementTransferJson(
            from: partyJson('fund', 'p1'),
            to: partyJson('member', 'p2'),
            amount: 90000,
            payee: paymentAccountJson(),
          ),
        ],
      );
    await _open(tester, server, ids: ['pay-1']);

    await tester.tap(_button(FilledButton, 'پرداخت از صندوق'));
    await tester.pumpAndSettle();

    expect(find.text('۶۰۳۷ ۹۹۱۲ ۳۴۵۶ ۷۸۹۰'), findsOneWidget);
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();
    expect(server.posts('/transfers').single.body, {
      'id': 'pay-1',
      'kind': 'payout',
      'amount': 90000,
      'to_person_id': 'p2',
    });
  });

  testWidgets('what waits for an answer is asked for by status, not cut from page one',
      (tester) async {
    final server = await _open(tester, _Server());

    final transfers = server.adapterLog.firstWhere((r) => r.path.endsWith('/transfers'));
    expect(transfers.uri.queryParameters, {'status': 'pending', 'limit': '100'});
    final debts = server.adapterLog.where((r) => r.path.endsWith('/debts'));
    expect(
      debts.map((r) => r.uri.queryParameters['status']),
      containsAll(<String?>['pending', null]),
    );
  });

  testWidgets('a lost answer on a debt freezes the form and retries the same id',
      (tester) async {
    final server = _Server()..failNetworkTimes = 1;
    await _open(tester, server, ids: ['debt-1', 'debt-2']);

    await tester.tap(find.text('ثبت بدهی یا طلب'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(DropdownButtonFormField<String>));
    await tester.pumpAndSettle();
    await tester.tap(find.text('رضا').last);
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'مبلغ (تومان)'), '500000');
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    expect(
      tester.widget<TextField>(find.widgetWithText(TextField, 'مبلغ (تومان)')).enabled,
      isFalse,
    );
    await tester.tap(_button(FilledButton, 'ثبت'));
    await tester.pumpAndSettle();

    final posts = server.posts('/debts');
    expect(posts, hasLength(2));
    expect(posts.first.body, posts.last.body);
    expect((posts.last.body! as Map)['id'], 'debt-1');
  });

  testWidgets('people that cannot be loaded show an error with a retry', (tester) async {
    final server = _Server()..peopleFail = true;
    await _open(tester, server);

    // Names are needed for everything below the balance.
    expect(find.text('صندوق‌دار: رضا'), findsNothing);
    expect(find.widgetWithText(TextButton, 'تلاش دوباره'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);

    server.peopleFail = false;
    await tester.tap(find.widgetWithText(TextButton, 'تلاش دوباره'));
    await tester.pumpAndSettle();
    expect(find.text('صندوق‌دار: رضا'), findsOneWidget);
  });
}
