import 'dart:async';

import 'package:dio/dio.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';

import '../helpers/expenses.dart';
import '../helpers/fakes.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _one = '$expensesPath/x1';

Never _lost(RecordedRequest r) => throw DioException(
  requestOptions: RequestOptions(path: r.path),
  type: DioExceptionType.connectionError,
);

bool _selected(WidgetTester tester, String personId) =>
    switch (tester.widget(find.byKey(Key('payer-$personId')))) {
      final ChoiceChip chip => chip.selected,
      final FilterChip chip => chip.selected,
      _ => false,
    };

String _message(WidgetTester tester) =>
    tester.widget<Text>(find.byKey(const Key('form-message'))).data!;

String _text(WidgetTester tester, String key) =>
    tester.widget<Text>(find.byKey(Key(key))).data!;

Future<void> _fillLump(WidgetTester tester) async {
  await type(tester, 'expense-title', 'شام');
  await type(tester, 'expense-amount', '۴۰۰۰۰۰');
}

Map<String, Object?> _body(RecordedRequest r) =>
    Map<String, Object?>.from(r.body! as Map);

void main() {
  setUpAll(loadAppFonts);

  group('list', () {
    testWidgets('shows the total, the items and the add button', (tester) async {
      final server = ExpenseServer(
        expenses: [
          expenseJson(id: 'x2', title: 'بنزین', category: 'unheard-of'),
          expenseJson(
            amount: 600000,
            payers: [
              payerJson('p1', 500000),
              payerJson('p2', 100000, name: 'رضا'),
            ],
          ),
        ],
      );
      await server.openList(tester);

      expect(_text(tester, 'expense-total'), '۱,۰۰۰,۰۰۰ تومان');
      expect(find.text('پرداخت: علی، رضا'), findsOneWidget);
      // An unknown category.
      expect(find.text('سایر'), findsOneWidget);
      expect(
        tester.getTopLeft(find.text('بنزین')).dy,
        lessThan(tester.getTopLeft(find.text('شام')).dy),
      );
      expect(find.byKey(const Key('add-expense')), findsOneWidget);
      // The hub and the list on top of it.
      expect(server.secure.holders, 2);

      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      expect(server.secure.holders, 1);
    });

    testWidgets('has no add button when the event is read-only', (tester) async {
      final server = ExpenseServer()..canAdd = false;
      await server.openList(tester);
      expect(find.text('هنوز هزینه‌ای ثبت نشده است'), findsOneWidget);
      expect(find.byKey(const Key('add-expense')), findsNothing);
    });

    testWidgets('404 closes the list', (tester) async {
      var gone = false;
      final server = ExpenseServer(
        handler: (r) => gone && r.path == expensesPath
            ? errorBody(404, 'not_found')
            : null,
      );
      gone = true;
      await server.openList(tester);

      expect(find.byKey(const Key('expense-total')), findsNothing);
      expect(
        find.text('دورهمی پیدا نشد یا دیگر برایت قابل مشاهده نیست'),
        findsOneWidget,
      );
    });
  });

  group('add', () {
    testWidgets('the current user is the one payer chosen', (tester) async {
      final server = ExpenseServer(
        handler: (r) => r.method == 'POST'
            ? jsonBody(201, expenseJson(id: formId))
            : null,
      );
      await server.openForm(tester);

      expect(_selected(tester, 'p1'), isTrue);
      expect(_selected(tester, 'p2'), isFalse);
      // A dependent has no account.
      expect(find.byKey(const Key('payer-p4')), findsNothing);
      expect(find.text('ذخیره هزینه'), findsOneWidget);
      // On top of the hub's and the list's.
      expect(server.secure.holders, 3);

      await _fillLump(tester);
      expect(fieldText(tester, 'expense-amount'), '۴۰۰,۰۰۰');
      await save(tester);

      expect(_body(server.writes.single), {
        'id': formId,
        'title': 'شام',
        'category': 'other',
        'kind': 'lump',
        'amount': 400000,
        'payers': [
          {'person_id': 'p1', 'amount': 400000},
        ],
      });
      expect(find.byKey(const Key('save-expense')), findsNothing);
      expect(server.secure.holders, 2);
    });

    testWidgets('nothing is sent while something is missing', (tester) async {
      final server = ExpenseServer();
      await server.openForm(tester);
      await save(tester);
      expect(_message(tester), 'عنوان باید ۱ تا ۶۴ نویسه باشد');
      expect(server.writes, isEmpty);
    });

    testWidgets('several payers see the remaining difference', (tester) async {
      final server = ExpenseServer(
        handler: (r) => r.method == 'POST'
            ? jsonBody(201, expenseJson(id: formId))
            : null,
      );
      await server.openForm(tester);
      await _fillLump(tester);
      await tapVisible(tester, find.byKey(const Key('split-payers')));
      expect(fieldText(tester, 'share-p1'), '۴۰۰,۰۰۰');
      await tapVisible(tester, find.byKey(const Key('payer-p2')));

      await type(tester, 'share-p1', '۳۰۰۰۰۰');
      expect(
        _text(tester, 'payers-remaining'),
        '۱۰۰,۰۰۰ تومان باقی مانده است',
      );
      await save(tester);
      expect(server.writes, isEmpty);

      await type(tester, 'share-p2', '١٥٠٠٠٠');
      expect(
        _text(tester, 'payers-remaining'),
        'جمع پرداخت‌ها ۵۰,۰۰۰ تومان بیشتر از مبلغ کل است',
      );
      await type(tester, 'share-p2', '۱۰۰۰۰۰');
      expect(
        _text(tester, 'payers-remaining'),
        'جمع پرداخت‌ها با مبلغ کل برابر است',
      );
      await save(tester);
      expect(_body(server.writes.single)['payers'], [
        {'person_id': 'p1', 'amount': 300000},
        {'person_id': 'p2', 'amount': 100000},
      ]);
    });

    testWidgets('itemised: lines, quantity and a discount', (tester) async {
      final server = ExpenseServer(
        handler: (r) => r.method == 'POST'
            ? jsonBody(201, expenseJson(id: formId))
            : null,
      );
      await server.openForm(tester);
      await tester.tap(find.text('ریز اقلام'));
      await tester.pumpAndSettle();
      await type(tester, 'expense-title', 'ناهار');
      await type(tester, 'line-name-0', 'کباب');
      await tapVisible(tester, find.byKey(const Key('line-more-0')));
      await type(tester, 'line-quantity-0', '۳');
      await type(tester, 'line-unit-0', '۱۰۰۰۰۰');
      // Follows from the two.
      expect(fieldText(tester, 'line-amount-0'), '۳۰۰,۰۰۰');

      await tapVisible(tester, find.byKey(const Key('add-line')));
      await type(tester, 'line-name-1', 'نوشابه');
      await type(tester, 'line-amount-1', '۵۰۰۰۰');
      await tapVisible(tester, find.byKey(const Key('add-line')));
      await tapVisible(tester, find.byKey(const Key('line-remove-2')));

      await tapVisible(tester, find.text('تخفیف'));
      await type(tester, 'expense-adjustment', '۲۰۰۰۰');
      expect(_text(tester, 'computed-total'), '۳۳۰,۰۰۰ تومان');
      await save(tester);

      final body = _body(server.writes.single);
      expect(body.containsKey('amount'), isFalse);
      expect(body['adjustment'], -20000);
      expect(body['lines'], [
        {
          'name': 'کباب',
          'amount': 300000,
          'quantity': 3,
          'unit_price': 100000,
        },
        {'name': 'نوشابه', 'amount': 50000},
      ]);
      expect(body['payers'], [
        {'person_id': 'p1', 'amount': 330000},
      ]);
    });

    testWidgets('a retry reuses the id', (tester) async {
      var fail = true;
      final server = ExpenseServer(
        handler: (r) {
          if (r.method != 'POST') return null;
          if (fail) _lost(r);
          return jsonBody(200, expenseJson(id: formId));
        },
      );
      await server.openForm(tester);
      await _fillLump(tester);
      await save(tester);
      expect(find.byKey(const Key('form-message')), findsOneWidget);
      fail = false;
      await save(tester);

      expect(server.writes.map((r) => _body(r)['id']), [formId, formId]);
      expect(find.byKey(const Key('save-expense')), findsNothing);
    });

    testWidgets('an invalid payer reloads who may pay', (tester) async {
      late ExpenseServer server;
      server = ExpenseServer(
        handler: (r) {
          if (r.method != 'POST') return null;
          server.event = {
            ...server.event,
            'attendees': [(server.event['attendees']! as List)[1]],
          };
          return errorBody(400, 'invalid_payer');
        },
      );
      await server.openForm(tester);
      await _fillLump(tester);
      await save(tester);

      expect(find.byKey(const Key('payer-p1')), findsNothing);
      expect(
        _message(tester),
        'پرداخت‌کننده باید عضو دارای حساب و حاضر در دورهمی باشد',
      );
    });

    testWidgets('409 not_editable closes the form', (tester) async {
      final server = ExpenseServer(
        handler: (r) =>
            r.method == 'POST' ? errorBody(409, 'not_editable') : null,
      );
      await server.openForm(tester);
      await _fillLump(tester);
      await save(tester);
      expect(find.byKey(const Key('save-expense')), findsNothing);
      expect(find.text('این دورهمی دیگر قابل ویرایش نیست'), findsOneWidget);
    });

    testWidgets('photos go up after the expense; a failed one is retried', (
      tester,
    ) async {
      var uploads = 0;
      final server = ExpenseServer(
        handler: (r) {
          if (r.method != 'POST') return null;
          if (r.path == expensesPath) {
            return jsonBody(201, expenseJson(id: formId));
          }
          if (++uploads == 2) return errorBody(429, 'rate_limited');
          return jsonBody(
            201,
            expenseJson(id: formId, receipts: [receiptJson('r$uploads')]),
          );
        },
      )..photo = XFile('picked.jpg');
      await server.openForm(tester);
      await _fillLump(tester);
      await attachPhoto(tester);
      await attachPhoto(tester);
      expect(server.picked, hasLength(2));
      // Read into memory: the files are deleted at once.
      expect(server.discarded, hasLength(2));
      await save(tester);

      expect(
        find.text('هزینه ذخیره شد، ولی کار رسیدها کامل نشد'),
        findsOneWidget,
      );
      expect(find.byKey(const Key('expense-title')), findsNothing);
      await save(tester);

      expect(
        server.writes.map((r) => r.path),
        [
          expensesPath,
          '$expensesPath/$formId/receipts',
          '$expensesPath/$formId/receipts',
          '$expensesPath/$formId/receipts',
        ],
      );
      expect(find.byKey(const Key('save-expense')), findsNothing);
    });

    /// The create answer is lost; the retry, with a changed title, finds the
    /// own expense at [version].
    Future<ExpenseServer> conflict(WidgetTester tester, int version) async {
      var posts = 0;
      late ExpenseServer server;
      server = ExpenseServer(
        handler: (r) {
          if (r.method == 'PUT') {
            return jsonBody(200, expenseJson(id: formId, version: version + 1));
          }
          if (r.method != 'POST') return null;
          if (++posts == 1) _lost(r);
          server.expenses = [
            expenseJson(id: formId, title: 'از دیگری', version: version),
          ];
          return errorBody(409, 'expense_id_conflict');
        },
      );
      await server.openForm(tester);
      await _fillLump(tester);
      await save(tester);
      await type(tester, 'expense-title', 'نسخه من');
      await save(tester);
      return server;
    }

    testWidgets('an id conflict with an edited expense shows the server one', (
      tester,
    ) async {
      final server = await conflict(tester, 2);

      expect(fieldText(tester, 'expense-title'), 'از دیگری');
      expect(_message(tester), startsWith('این هزینه در این فاصله تغییر کرده'));
      // Who may pay was read again.
      expect(
        server.fakes.adapter.count('/v1/groups/g1/events/e1'),
        greaterThan(2),
      );
      // Saving now changes nothing of the other edit.
      await save(tester);
      expect(server.writes.where((r) => r.method == 'PUT'), isEmpty);
    });

    testWidgets('an id conflict at version 1 keeps what was typed', (
      tester,
    ) async {
      final server = await conflict(tester, 1);

      expect(fieldText(tester, 'expense-title'), 'نسخه من');
      expect(_message(tester), startsWith('این هزینه در تلاش قبلی'));
      await save(tester);
      final update = server.writes.last;
      expect(update.method, 'PUT');
      expect(_body(update)['title'], 'نسخه من');
      expect(_body(update)['version'], 1);
    });

    testWidgets('taking back an unconfirmed photo never hides a stored one', (
      tester,
    ) async {
      var sent = false;
      var offline = true;
      late ExpenseServer server;
      server = ExpenseServer(
        handler: (r) {
          const path = '$expensesPath/$formId';
          if (r.method == 'POST' && r.path == expensesPath) {
            return jsonBody(201, expenseJson(id: formId));
          }
          if (r.method == 'POST') {
            sent = true;
            _lost(r);
          }
          if (r.method == 'GET' && r.path == path) {
            if (offline) _lost(r);
            return jsonBody(
              200,
              expenseJson(id: formId, receipts: [receiptJson('r1')]),
            );
          }
          if (r.method == 'DELETE') {
            return jsonBody(200, expenseJson(id: formId, version: 3));
          }
          return null;
        },
      )..photo = XFile('picked.jpg');
      await server.openForm(tester);
      await _fillLump(tester);
      await attachPhoto(tester);
      await save(tester);
      expect(sent, isTrue);

      // The expense cannot be read: the photo stays, with the error.
      await tapVisible(tester, find.byTooltip('حذف رسید ۱'));
      expect(find.byTooltip('حذف رسید ۱'), findsOneWidget);
      expect(find.byKey(const Key('form-message')), findsOneWidget);
      expect(find.text('تمام'), findsNothing);
      expect(find.text('تلاش دوباره برای رسیدها'), findsOneWidget);

      // It had arrived: now a stored receipt, and the form says so.
      offline = false;
      await tapVisible(tester, find.byTooltip('حذف رسید ۱'));
      expect(find.byKey(const Key('stored-receipt-r1')), findsOneWidget);
      expect(_message(tester), startsWith('این عکس قبلاً بارگذاری شده بود'));
      expect(server.writes.where((r) => r.method == 'DELETE'), isEmpty);

      // Removing it again deletes it on the server.
      await tapVisible(tester, find.byTooltip('حذف رسید ۱'));
      expect(find.text('تمام'), findsNothing);
      await save(tester);
      expect(
        server.writes.last.path,
        '$expensesPath/$formId/receipts/r1',
      );
      expect(server.writes.last.method, 'DELETE');
      expect(find.byKey(const Key('save-expense')), findsNothing);
    });

    testWidgets('at most five photos, and one can be taken back', (
      tester,
    ) async {
      final server = ExpenseServer()..photo = XFile('picked.jpg');
      await server.openForm(tester);
      for (var i = 0; i < 5; i++) {
        await attachPhoto(tester);
      }
      TextButton add() => tester.widget<TextButton>(
        find.ancestor(
          of: find.text('افزودن عکس رسید'),
          matching: find.byWidgetPredicate((w) => w is TextButton),
        ),
      );
      expect(add().onPressed, isNull);
      await tapVisible(tester, find.byTooltip('حذف رسید ۱'));
      expect(add().onPressed, isNotNull);
    });
  });

  group('detail and edit', () {
    ExpenseServer itemised({
      bool canEdit = true,
      ResponseBody? Function(RecordedRequest r)? handler,
    }) => ExpenseServer(
      handler: handler,
      expenses: [
        expenseJson(
          kind: 'itemised',
          canEdit: canEdit,
          version: 3,
          lines: [lineJson('l1')],
          receipts: [receiptJson('r1', lineId: 'l1')],
        ),
      ],
    );

    testWidgets('shows lines, payers, receipts and the viewer', (tester) async {
      final server = itemised();
      await server.openDetail(tester);

      expect(find.text('کباب'), findsOneWidget);
      expect(find.text('ثبت‌کننده: علی'), findsOneWidget);
      expect(find.text('ثبت شد • علی'), findsOneWidget);
      expect(server.secure.holders, 3);

      await tapVisible(tester, find.byKey(const Key('receipt-r1')));
      expect(find.byType(InteractiveViewer), findsOneWidget);
      expect(server.secure.holders, 4);
    });

    testWidgets('an expired receipt URL is fetched again once', (tester) async {
      var reads = 0;
      final server = ExpenseServer(
        expenses: [expenseJson()],
        handler: (r) => r.method == 'GET' && r.path == _one
            ? jsonBody(
                200,
                expenseJson(
                  receipts: [
                    receiptJson(
                      'r1',
                      url: 'https://store.example.org/${++reads}',
                    ),
                  ],
                ),
              )
            : null,
      )..brokenUrls.add('https://store.example.org/1');
      await server.openDetail(tester);
      await tester.runAsync(() => Future<void>.delayed(Duration.zero));
      await tester.pumpAndSettle();

      expect(reads, 2);
      expect(server.imageUrls, contains('https://store.example.org/2'));
    });

    testWidgets('a viewer who may not edit gets no buttons', (tester) async {
      final server = itemised(canEdit: false);
      await server.openDetail(tester);
      expect(find.byKey(const Key('edit-expense')), findsNothing);
      expect(find.byKey(const Key('delete-expense')), findsNothing);
    });

    testWidgets('older history is loaded on demand', (tester) async {
      final server = itemised(
        handler: (r) {
          if (r.path != '$_one/history') return null;
          return r.uri.queryParameters['cursor'] == null
              ? jsonBody(
                  200,
                  [revisionJson(2)],
                  headers: {
                    'next-cursor': ['older'],
                  },
                )
              : jsonBody(200, [revisionJson(1, action: 'created')]);
        },
      );
      await server.openDetail(tester);
      expect(find.byKey(const Key('revision-1')), findsNothing);
      await tapVisible(tester, find.byKey(const Key('history-more')));
      expect(find.byKey(const Key('revision-2')), findsOneWidget);
      expect(find.byKey(const Key('revision-1')), findsOneWidget);
      expect(find.byKey(const Key('history-more')), findsNothing);
    });

    testWidgets('an unknown expense closes with a message', (tester) async {
      final server = itemised(
        handler: (r) => r.path == _one ? errorBody(404, 'not_found') : null,
      );
      await server.openDetail(tester);
      expect(
        find.text('هزینه پیدا نشد یا دیگر برایت قابل مشاهده نیست'),
        findsOneWidget,
      );
      expect(find.byKey(const Key('expense-total')), findsOneWidget);
    });

    testWidgets('delete sends the version', (tester) async {
      final server = itemised(
        handler: (r) => r.method == 'DELETE' ? jsonBody(204, null) : null,
      );
      await server.openDetail(tester);
      await tester.tap(find.byKey(const Key('delete-expense')));
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(FilledButton, 'حذف هزینه'));
      await tester.pumpAndSettle();

      expect(server.writes.single.uri.query, 'version=3');
      expect(find.byKey(const Key('expense-total')), findsOneWidget);
    });

    testWidgets('403 on delete says so and stays', (tester) async {
      final server = itemised(
        handler: (r) => r.method == 'DELETE'
            ? errorBody(403, 'not_expense_editor')
            : null,
      );
      await server.openDetail(tester);
      await tester.tap(find.byKey(const Key('delete-expense')));
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(FilledButton, 'حذف هزینه'));
      await tester.pumpAndSettle();

      expect(
        find.text(
          'فقط ثبت‌کننده یا پرداخت‌کننده هزینه، برگزارکننده یا مدیر می‌تواند آن را تغییر دهد',
        ),
        findsOneWidget,
      );
      expect(find.byKey(const Key('delete-expense')), findsOneWidget);
    });

    Future<void> openEdit(WidgetTester tester, ExpenseServer server) async {
      await server.openDetail(tester);
      await tester.tap(find.byKey(const Key('edit-expense')));
      await tester.pumpAndSettle();
    }

    testWidgets('an update sends the version and keeps line ids', (
      tester,
    ) async {
      final server = itemised(
        handler: (r) =>
            r.method == 'PUT' ? jsonBody(200, expenseJson(version: 4)) : null,
      );
      await openEdit(tester, server);
      expect(fieldText(tester, 'line-amount-0'), '۴۰۰,۰۰۰');
      await type(tester, 'expense-title', 'شام دوم');
      await save(tester);

      final body = _body(server.writes.single);
      expect(body['version'], 3);
      expect(((body['lines']! as List).single as Map)['id'], 'l1');
    });

    testWidgets('removing a receipt alone sends no update', (tester) async {
      final server = itemised(
        handler: (r) =>
            r.method == 'DELETE' ? jsonBody(200, expenseJson()) : null,
      );
      await openEdit(tester, server);
      await tapVisible(tester, find.byTooltip('حذف رسید ۱'));
      await save(tester);

      expect(server.writes.single.path, '$_one/receipts/r1');
    });

    // A payer who is not otherwise an editor removes themself: the answer to
    // the update says they may no longer edit.
    const droppedMessage =
        'هزینه ذخیره شد، ولی تغییر عکس‌ها اعمال نشد؛ '
        'دیگر نمی‌توانی این هزینه را ویرایش کنی';

    ExpenseServer losingEdit() => itemised(
      handler: (r) => r.method == 'PUT'
          ? jsonBody(200, expenseJson(version: 4, canEdit: false))
          : null,
    );

    /// Saves a change of payer and checks that the update was the only write
    /// and that the form closed, leaving the detail.
    Future<void> saveWithoutSelf(
      WidgetTester tester,
      ExpenseServer server,
    ) async {
      await tapVisible(tester, find.byKey(const Key('payer-p2')));
      await save(tester);

      expect(server.writes.single.method, 'PUT');
      expect(find.byKey(const Key('save-expense')), findsNothing);
      expect(find.byKey(const Key('delete-expense')), findsOneWidget);
    }

    testWidgets('losing the right to edit drops a pending upload', (
      tester,
    ) async {
      final server = losingEdit()..photo = XFile('picked.jpg');
      await openEdit(tester, server);
      await attachPhoto(tester);
      await saveWithoutSelf(tester, server);

      expect(find.text(droppedMessage), findsOneWidget);
      expect(find.text('هزینه ذخیره شد'), findsNothing);
      expect(server.discarded.single.path, 'picked.jpg');
    });

    testWidgets('losing the right to edit drops a pending removal', (
      tester,
    ) async {
      final server = losingEdit();
      await openEdit(tester, server);
      await tapVisible(tester, find.byTooltip('حذف رسید ۱'));
      await saveWithoutSelf(tester, server);

      expect(find.text(droppedMessage), findsOneWidget);
      expect(find.text('هزینه ذخیره شد'), findsNothing);
    });

    testWidgets('losing the right to edit with nothing pending says saved', (
      tester,
    ) async {
      final server = losingEdit();
      await openEdit(tester, server);
      await saveWithoutSelf(tester, server);

      expect(find.text('هزینه ذخیره شد'), findsOneWidget);
      expect(find.text(droppedMessage), findsNothing);
    });

    testWidgets('stale_version reloads the expense and says so', (tester) async {
      late ExpenseServer server;
      server = itemised(
        handler: (r) {
          if (r.method != 'PUT') return null;
          if (_body(r)['version'] == 3) {
            server.expenses = [expenseJson(title: 'از دیگری', version: 4)];
            return errorBody(409, 'stale_version');
          }
          return jsonBody(200, expenseJson(version: 5));
        },
      );
      await openEdit(tester, server);
      await type(tester, 'expense-title', 'نسخه من');
      await save(tester);

      expect(fieldText(tester, 'expense-title'), 'از دیگری');
      expect(_message(tester), startsWith('این هزینه در این فاصله تغییر کرده'));

      await type(tester, 'expense-title', 'دوباره');
      await save(tester);
      expect(_body(server.writes.last)['version'], 4);
    });

    testWidgets('404 on update closes form and detail', (tester) async {
      late ExpenseServer server;
      server = itemised(
        handler: (r) {
          if (r.method != 'PUT') return null;
          server.expenses = [];
          return errorBody(404, 'not_found');
        },
      );
      await openEdit(tester, server);
      await type(tester, 'expense-title', 'نسخه من');
      await save(tester);

      expect(find.byKey(const Key('save-expense')), findsNothing);
      expect(find.byKey(const Key('delete-expense')), findsNothing);
      expect(find.byKey(const Key('expense-total')), findsOneWidget);
    });
  });

  group('payers elsewhere', () {
    testWidgets('dropping a payer from the attendees is explained', (
      tester,
    ) async {
      final server = ExpenseServer(
        handler: (r) =>
            r.method == 'PUT' ? errorBody(409, 'attendee_is_payer') : null,
      );
      await pumpApp(tester, overrides: server.fakes.overrides);
      await tapVisible(tester, find.byKey(const Key('event-e1')));
      await tapVisible(tester, find.text('ویرایش حاضرین'));
      await tapVisible(tester, find.byKey(const Key('pick-p1')));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'ذخیره'));

      expect(
        find.text(
          'کسی که برداشتی پرداخت‌کننده یک هزینه است؛ '
          'اول آن هزینه را ویرایش یا حذف کن',
        ),
        findsOneWidget,
      );
    });

    testWidgets('cancelling an event with expenses is explained', (
      tester,
    ) async {
      final server = ExpenseServer(
        handler: (r) =>
            r.method == 'POST' ? errorBody(409, 'event_has_expenses') : null,
      );
      await pumpApp(tester, overrides: server.fakes.overrides);
      await tapVisible(tester, find.byKey(const Key('event-e1')));
      await tester.tap(find.byTooltip('گزینه‌های دورهمی'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('لغو دورهمی'));
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(FilledButton, 'لغو دورهمی'));
      await tester.pumpAndSettle();

      expect(
        find.text(
          'این دورهمی هزینه دارد؛ برای لغو، اول هزینه‌ها را حذف کن',
        ),
        findsOneWidget,
      );
    });
  });

  testWidgets('the screenshot protection holds from the event to a receipt', (
    tester,
  ) async {
    // The real ref-counting; what reaches Android is recorded.
    final calls = <bool>[];
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SecureWindow.channel, (call) async {
      calls.add(call.arguments as bool);
      return null;
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(SecureWindow.channel, null),
    );
    final server = ExpenseServer(expenses: [expenseJson()]);
    await pumpApp(tester, overrides: server.fakes.overrides);
    expect(calls, isEmpty);

    // The hub alone is protected: it shows the total.
    await tapVisible(tester, find.byKey(const Key('event-e1')));
    expect(calls, [true]);
    await tapVisible(tester, find.byKey(const Key('expenses-tile')));
    await tapVisible(tester, find.byKey(const Key('expense-x1')));
    for (var i = 0; i < 2; i++) {
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
    }
    // Back on the hub, never lifted on the way.
    expect(find.byKey(const Key('expenses-tile')), findsOneWidget);
    expect(calls, [true]);

    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();
    expect(calls, [true, false]);
  });

  testWidgets('an image decoded while signing out is forgotten too', (
    tester,
  ) async {
    final server = ExpenseServer();
    await server.openList(tester);
    final cache = PaintingBinding.instance.imageCache;
    const key = 'filled during teardown';
    // Registered first, so it runs in the teardown frame after the immediate
    // clear and before the app's second one.
    var filled = false;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      filled = true;
      cache.putIfAbsent(
        key,
        () => OneFrameImageStreamCompleter(Completer<ImageInfo>().future),
      );
    });

    expenseContainer(tester)
        .read(authControllerProvider.notifier)
        .sessionExpired();
    await tester.pumpAndSettle();

    expect(filled, isTrue);
    expect(cache.containsKey(key), isFalse);
  });

  testWidgets('signing out forgets decoded images', (tester) async {
    final server = ExpenseServer(
      expenses: [
        expenseJson(receipts: [receiptJson('r1')]),
      ],
    );
    await server.openDetail(tester);
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await tester.pumpAndSettle();
    final cache = PaintingBinding.instance.imageCache;
    expect(cache.currentSize + cache.liveImageCount, greaterThan(0));

    expenseContainer(tester)
        .read(authControllerProvider.notifier)
        .sessionExpired();
    await tester.pumpAndSettle();

    expect(cache.currentSize, 0);
  });
}
