import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/expense_models.dart';
import 'package:dongino/api/expenses_api.dart';
import 'package:dongino/expenses/expense_draft.dart';
import 'package:dongino/expenses/expense_save.dart';
import 'package:dongino/features/auth/auth_error_text.dart';
import 'package:dongino/features/expenses/expense_format.dart';
import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/expenses.dart';
import '../helpers/fakes.dart';

const _one = '$expensesPath/$formId';

/// A fake that drops the connection.
Never _lost(RecordedRequest r) => throw DioException(
  requestOptions: RequestOptions(path: r.path),
  type: DioExceptionType.connectionError,
);

Matcher _error(ApiErrorCode code) =>
    throwsA(isA<ApiException>().having((e) => e.code, 'code', code));

const _draft = ExpenseDraft(
  title: 'شام',
  category: ExpenseCategory.food,
  kind: ExpenseKind.lump,
  lumpAmount: 400000,
  singlePayer: 'p1',
);

(ExpensesApi, FakeAdapter) _api(FakeHandler handler) {
  final adapter = FakeAdapter(handler);
  return (ExpensesApi(fakeDio(adapter)), adapter);
}

ExpenseSave _newSave(ExpensesApi api) => ExpenseSave(
  api: api,
  groupId: 'g1',
  eventId: 'e1',
  myPersonId: 'p1',
  newId: formId,
);

final _bytes = Uint8List.fromList([1, 2, 3]);

void main() {
  group('models', () {
    test('an unknown category and action stay readable', () {
      final expense = Expense.fromJson(expenseJson(category: 'rockets'));
      expect(expense.category, ExpenseCategory.other);
      expect(
        ExpenseRevision.fromJson(revisionJson(2, action: 'new_one')).action,
        ExpenseAction.unknown,
      );
    });

    test('reads lines, payers and receipts', () {
      final expense = Expense.fromJson(
        expenseJson(
          kind: 'itemised',
          adjustment: -1,
          lines: [lineJson('l1', quantity: 2, unitPrice: 200000)],
          receipts: [receiptJson('r1', lineId: 'l1')],
          payers: [payerJson('p1', 400000, name: null)],
        ),
      );
      expect(expense.lines.single.unitPrice, 200000);
      expect(expense.receipts.single.lineId, 'l1');
      expect(expense.payers.single.displayName, isNull);
      expect(expense.adjustment, -1);
    });

    test('a fraction for money is an error, never rounded', () async {
      final (api, _) = _api(
        (r) => ResponseBody.fromString(
          '{"total": 1.0, "expense_count": 0, "can_add": true, '
          '"expenses": []}',
          200,
          headers: {
            Headers.contentTypeHeader: [Headers.jsonContentType],
          },
        ),
      );
      await expectLater(api.expenses('g1', 'e1'), _error(ApiErrorCode.unknown));
    });
  });

  group('requests', () {
    test('delete sends the version; history reads the cursor', () async {
      final (api, adapter) = _api(
        (r) => r.method == 'DELETE'
            ? jsonBody(204, null)
            : jsonBody(
                200,
                [revisionJson(2)],
                headers: {
                  'next-cursor': ['next'],
                },
              ),
      );
      await api.delete('g1', 'e1', 'x1', version: 3);
      final page = await api.history(
        'g1',
        'e1',
        'x1',
        limit: 20,
        cursor: 'here',
      );
      expect(adapter.requests.first.uri.query, 'version=3');
      expect(adapter.requests.last.path, '$expensesPath/x1/history');
      expect(adapter.requests.last.uri.queryParameters, {
        'limit': '20',
        'cursor': 'here',
      });
      expect(page.nextCursor, 'next');
      expect(page.revisions.single.snapshot.payers.single.amount, 400000);
    });

    test('a receipt is a multipart file with a fixed name', () async {
      final (api, adapter) = _api((r) => jsonBody(201, expenseJson()));
      await api.addReceipt('g1', 'e1', 'x1', _bytes);
      final form = adapter.requests.single.body! as FormData;
      expect(form.files.single.key, 'file');
      expect(form.files.single.value.filename, 'receipt');
    });

    test('every code of ADR-0006 has its own Persian and English text', () {
      const codes = {
        'invalid_expense_title': 400,
        'invalid_line': 400,
        'invalid_amount': 400,
        'invalid_payer': 400,
        'payer_sum_mismatch': 400,
        'unsupported_image': 400,
        'invalid_cursor': 400,
        'not_expense_editor': 403,
        'not_found': 404,
        'not_editable': 409,
        'stale_version': 409,
        'expense_id_conflict': 409,
        'limit_reached': 409,
        'attendee_is_payer': 409,
        'member_is_payer': 409,
        'event_has_expenses': 409,
        'too_large': 413,
        'invalid_organizer': 400,
        'event_not_started': 409,
        'no_attendees': 409,
        'invalid_bearer': 400,
        'invalid_sponsor': 400,
      };
      for (final locale in const [Locale('fa'), Locale('en')]) {
        final l10n = lookupAppLocalizations(locale);
        final texts = <String>{};
        for (final MapEntry(key: wire, value: status) in codes.entries) {
          final request = RequestOptions(path: '/x');
          final error = ApiException.fromDio(
            DioException(
              requestOptions: request,
              response: Response(
                requestOptions: request,
                statusCode: status,
                data: {'error': wire},
              ),
            ),
          );
          expect(error.code.wire, wire);
          final text = authErrorText(l10n, error);
          expect(text, isNot(l10n.errorUnknown), reason: wire);
          texts.add(text);
        }
        expect(texts, hasLength(codes.length));
        expect(
          expenseErrorText(l10n, const ApiException(ApiErrorCode.notFound)),
          l10n.errorExpenseNotFound,
        );
      }
    });

    test('amounts are written in the language of the app', () {
      expect(
        moneyText(lookupAppLocalizations(const Locale('fa')), 1250000),
        '۱,۲۵۰,۰۰۰ تومان',
      );
      expect(
        moneyText(lookupAppLocalizations(const Locale('en')), -1000),
        '−1,000 toman',
      );
    });
  });

  group('saving', () {
    test('a retry after a lost answer sends the same id and body', () async {
      var fail = true;
      final (api, adapter) = _api((r) {
        if (fail) _lost(r);
        return jsonBody(200, expenseJson(id: formId));
      });
      final save = _newSave(api);
      await expectLater(save.saveFields(_draft), _error(ApiErrorCode.network));
      fail = false;
      await save.saveFields(_draft);

      expect(adapter.requests.map((r) => r.method), ['POST', 'POST']);
      expect(adapter.requests[0].body, adapter.requests[1].body);
      expect((adapter.requests[1].body! as Map)['id'], formId);
      expect(save.saved!.id, formId);
    });

    test('an id conflict with the own expense turns into an update', () async {
      final (api, adapter) = _api(
        (r) => switch (r.method) {
          'POST' => errorBody(409, 'expense_id_conflict'),
          'GET' => jsonBody(200, expenseJson(id: formId, amount: 5)),
          _ => jsonBody(200, expenseJson(id: formId, version: 2)),
        },
      );
      final save = _newSave(api);
      await expectLater(
        save.saveFields(_draft),
        throwsA(isA<EarlierSaveFound>()),
      );
      await save.saveFields(_draft);
      expect(adapter.requests.map((r) => r.method), ['POST', 'GET', 'PUT']);
      expect(adapter.requests.last.path, _one);
      expect((adapter.requests.last.body! as Map)['version'], 1);
    });

    test('an id conflict with another or a deleted expense stays', () async {
      for (final found in [
        () => jsonBody(200, expenseJson(id: formId, createdBy: 'p2')),
        () => errorBody(404, 'not_found'),
      ]) {
        final (api, _) = _api(
          (r) => r.method == 'POST'
              ? errorBody(409, 'expense_id_conflict')
              : found(),
        );
        final save = _newSave(api);
        await expectLater(
          save.saveFields(_draft),
          _error(ApiErrorCode.expenseIdConflict),
        );
        expect(save.saved, isNull);
      }
    });

    test('a failed upload keeps the expense and is retried alone', () async {
      var uploads = 0;
      final (api, adapter) = _api((r) {
        if (r.path == expensesPath) {
          return jsonBody(201, expenseJson(id: formId));
        }
        if (r.method == 'GET') return jsonBody(200, expenseJson(id: formId));
        if (++uploads == 1) return errorBody(429, 'rate_limited');
        return jsonBody(201, expenseJson(id: formId, version: 2));
      });
      final save = _newSave(api)..uploads.add(PendingReceipt(_bytes));
      await save.saveFields(_draft);
      await expectLater(
        save.syncReceipts(),
        _error(ApiErrorCode.rateLimited),
      );
      expect(save.saved, isNotNull);
      expect(save.uploads, hasLength(1));
      await save.syncReceipts();

      expect(save.uploads, isEmpty);
      expect(save.saved!.version, 2);
      expect(adapter.count(expensesPath), 1);
      // A refusal says the photo was not stored: no need to look first.
      expect(adapter.requests.where((r) => r.method == 'GET'), isEmpty);
    });

    test('after a lost upload answer the expense is read first', () async {
      var stored = false;
      final (api, adapter) = _api((r) {
        final now = expenseJson(
          id: formId,
          receipts: [if (stored) receiptJson('r1')],
        );
        if (r.path == expensesPath) return jsonBody(201, now);
        if (r.method == 'GET') return jsonBody(200, now);
        stored = true;
        _lost(r);
      });
      final save = _newSave(api)..uploads.add(PendingReceipt(_bytes));
      await save.saveFields(_draft);
      await expectLater(save.syncReceipts(), _error(ApiErrorCode.network));
      await save.syncReceipts();

      expect(save.uploads, isEmpty);
      expect(
        adapter.requests.where((r) => r.path == '$_one/receipts'),
        hasLength(1),
      );
    });

    test('a lost upload that never arrived is sent again', () async {
      var uploads = 0;
      final (api, _) = _api((r) {
        if (r.method == 'GET') return jsonBody(200, expenseJson(id: formId));
        if (r.path == expensesPath) {
          return jsonBody(201, expenseJson(id: formId));
        }
        if (++uploads == 1) _lost(r);
        return jsonBody(
          201,
          expenseJson(id: formId, receipts: [receiptJson('r1')]),
        );
      });
      final save = _newSave(api)..uploads.add(PendingReceipt(_bytes));
      await save.saveFields(_draft);
      await expectLater(save.syncReceipts(), _error(ApiErrorCode.network));
      await save.syncReceipts();
      expect(uploads, 2);
      expect(save.uploads, isEmpty);
    });

    /// A save whose one upload got no answer; [stored] says whether the
    /// server kept it, [offline] makes the next read fail.
    Future<(ExpenseSave, FakeAdapter)> unconfirmed({
      required bool stored,
      bool Function()? offline,
    }) async {
      var sent = false;
      final (api, adapter) = _api((r) {
        if (r.path == expensesPath) {
          return jsonBody(201, expenseJson(id: formId));
        }
        if (r.method == 'GET') {
          if (offline?.call() ?? false) _lost(r);
          return jsonBody(
            200,
            expenseJson(
              id: formId,
              receipts: [
                if (sent && stored) receiptJson('r1'),
                // Someone else's does not count.
                if (sent) receiptJson('r2', by: 'p2'),
              ],
            ),
          );
        }
        sent = true;
        _lost(r);
      });
      final save = _newSave(api)..uploads.add(PendingReceipt(_bytes));
      await save.saveFields(_draft);
      await expectLater(save.syncReceipts(), _error(ApiErrorCode.network));
      return (save, adapter);
    }

    test('taking back an unconfirmed photo finds a stored one', () async {
      final (save, _) = await unconfirmed(stored: true);
      expect(await save.discardUpload(save.uploads.single), {'r1'});
      expect(save.uploads, isEmpty);
      expect(save.saved!.receipts.map((r) => r.id), contains('r1'));
    });

    test('taking back a photo that never arrived just drops it', () async {
      final (save, _) = await unconfirmed(stored: false);
      expect(await save.discardUpload(save.uploads.single), isEmpty);
      expect(save.uploads, isEmpty);
    });

    test('the photo stays pending when the expense cannot be read', () async {
      var offline = true;
      final (save, _) = await unconfirmed(
        stored: true,
        offline: () => offline,
      );
      await expectLater(
        save.discardUpload(save.uploads.single),
        _error(ApiErrorCode.network),
      );
      expect(save.uploads, hasLength(1));
      // Still unconfirmed: the next try looks again.
      offline = false;
      expect(await save.discardUpload(save.uploads.single), {'r1'});
    });

    test('a photo that was never sent is dropped without a request', () async {
      final (api, adapter) = _api((r) => jsonBody(500, null));
      final save = _newSave(api)..uploads.add(PendingReceipt(_bytes));
      expect(await save.discardUpload(save.uploads.single), isEmpty);
      expect(save.uploads, isEmpty);
      expect(adapter.requests, isEmpty);
    });

    test('removing a receipt that is gone already succeeds', () async {
      final (api, _) = _api(
        (r) => r.method == 'DELETE'
            ? errorBody(404, 'not_found')
            : jsonBody(200, expenseJson()),
      );
      final save = ExpenseSave(
        api: api,
        groupId: 'g1',
        eventId: 'e1',
        myPersonId: 'p1',
        existing: Expense.fromJson(expenseJson(receipts: [receiptJson('r1')])),
      )..removals.add('r1');
      await save.syncReceipts();
      expect(save.removals, isEmpty);
    });
  });
}
