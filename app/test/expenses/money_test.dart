import 'package:dongino/api/event_models.dart';
import 'package:dongino/api/expense_models.dart';
import 'package:dongino/expenses/expense_draft.dart';
import 'package:dongino/expenses/money.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/expenses.dart';

ExpenseDraft _draft({
  String title = 'شام',
  ExpenseKind kind = ExpenseKind.lump,
  int? lump = 400000,
  List<LineDraft> lines = const [],
  int adjustment = 0,
  bool split = false,
  String? single = 'p1',
  List<PayerShare> shares = const [],
}) => ExpenseDraft(
  title: title,
  category: ExpenseCategory.food,
  kind: kind,
  lumpAmount: lump,
  lines: lines,
  adjustment: adjustment,
  split: split,
  singlePayer: single,
  shares: shares,
);

const _line = LineDraft(name: 'کباب', amount: 300000);

void main() {
  group('parseAmount', () {
    test('reads Persian, Arabic-Indic and ASCII digits as integers', () {
      // Persian digits U+06F0.., Arabic-Indic U+0660..
      expect(parseAmount('۱۲۳۴۵۶۷۸۹۰'), 1234567890);
      expect(parseAmount('١٢٣٤٥٦٧٨٩٠'), 1234567890);
      expect(parseAmount('1234567890'), 1234567890);
      expect(parseAmount('۱٢3'), 123);
      expect(parseAmount('۱۲۳'), isA<int>());
    });

    test('ignores thousands separators and direction marks', () {
      for (final text in [
        '۱,۲۵۰,۰۰۰',
        '۱٬۲۵۰٬۰۰۰', // U+066C
        '۱،۲۵۰،۰۰۰', // U+060C
        '1 250 000',
        '‏۱,۲۵۰,۰۰۰‎',
      ]) {
        expect(parseAmount(text), 1250000, reason: text);
      }
    });

    test('refuses fractions, signs and anything else', () {
      for (final text in [
        '',
        '  ',
        '12.5',
        '۱۲٫۵', // the Persian decimal separator
        '۱۲/۵',
        '1e3',
        '-5',
        '−۵',
        '+5',
        '۵ تومان',
        '12345678901234',
      ]) {
        expect(parseAmount(text), isNull, reason: text);
      }
    });

    test('keeps the largest amount exact', () {
      expect(parseAmount('۱,۰۰۰,۰۰۰,۰۰۰,۰۰۰'), kMaxMoney);
    });
  });

  group('AmountInputFormatter', () {
    TextEditingValue type(String text, {String old = '', bool persian = true}) =>
        AmountInputFormatter(persian: persian).formatEditUpdate(
          TextEditingValue(text: old),
          TextEditingValue(
            text: text,
            selection: TextSelection.collapsed(offset: text.length),
          ),
        );

    test('groups while typing, with the digits of the language', () {
      expect(type('1250000').text, '۱,۲۵۰,۰۰۰');
      expect(type('١٢٥٠', persian: false).text, '1,250');
      expect(type('۱۲۵۰').selection.baseOffset, '۱,۲۵۰'.length);
    });

    test('refuses an edit instead of changing the number', () {
      expect(type('12.5', old: '۱۲').text, '۱۲');
      expect(type('12345678901234', old: '۱').text, '۱');
      expect(type('', old: '۱').text, '');
    });

    test('leading zeros are dropped', () {
      final value = type('0050');
      expect(value.text, '۵۰');
      expect(value.selection.baseOffset, 2);
    });
  });

  group('totals', () {
    test('an itemised total is the lines plus the signed adjustment', () {
      final draft = _draft(
        kind: ExpenseKind.itemised,
        lines: const [
          _line,
          LineDraft(name: 'نوشابه', amount: 50000),
          LineDraft(name: 'خالی'),
        ],
        adjustment: -20000,
      );
      expect(draft.total, 330000);
    });

    test('the single payer pays the whole total', () {
      expect(_draft().paid, 400000);
      expect(_draft().remaining, 0);
      expect(_draft(single: null).remaining, 400000);
    });

    test('shows what several payers leave over or cover too much', () {
      ExpenseDraft split(int? a, int? b) => _draft(
        split: true,
        shares: [PayerShare('p1', a), PayerShare('p2', b)],
      );
      expect(split(100000, null).remaining, 300000);
      expect(split(300000, 200000).remaining, -100000);
      expect(split(300000, 100000).remaining, 0);
    });

    test('stays exact at the largest sizes', () {
      final draft = _draft(
        kind: ExpenseKind.itemised,
        lines: List.filled(100, const LineDraft(name: 'a', amount: kMaxMoney)),
        adjustment: -kMaxMoney,
      );
      expect(draft.total, 99 * kMaxMoney);
      expect(draft.problems(), contains(DraftProblem.computedTotal));
    });
  });

  group('validation', () {
    test('a complete draft has no problem', () {
      expect(_draft().problems(), isEmpty);
    });

    test('title rules', () {
      expect(isValidExpenseText('  '), isFalse);
      expect(isValidExpenseText('a' * 64), isTrue);
      expect(isValidExpenseText('a' * 65), isFalse);
      expect(isValidExpenseText('می‌روم'), isTrue);
      // A right-to-left override.
      expect(isValidExpenseText('a${String.fromCharCode(0x202E)}b'), isFalse);
      expect(isValidExpenseText('a\nb'), isFalse);
    });

    test('the lump total is in range', () {
      for (final amount in [null, 0, kMaxMoney + 1]) {
        expect(
          _draft(lump: amount).problems(),
          contains(DraftProblem.amount),
          reason: '$amount',
        );
      }
    });

    test('line rules, quantity times unit price included', () {
      expect(lineProblem(_line), isNull);
      expect(
        lineProblem(const LineDraft(name: ' ', amount: 1)),
        DraftProblem.lineName,
      );
      expect(
        lineProblem(const LineDraft(name: 'a')),
        DraftProblem.lineAmount,
      );
      expect(
        lineProblem(const LineDraft(name: 'a', amount: 1, quantity: 100001)),
        DraftProblem.lineQuantity,
      );
      expect(
        lineProblem(const LineDraft(name: 'a', amount: 1, unitPrice: 0)),
        DraftProblem.lineUnitPrice,
      );
      expect(
        lineProblem(
          const LineDraft(name: 'a', amount: 100, quantity: 3, unitPrice: 33),
        ),
        DraftProblem.lineProduct,
      );
      expect(
        lineProblem(
          const LineDraft(name: 'a', amount: 99, quantity: 3, unitPrice: 33),
        ),
        isNull,
      );
      // Either one alone is only informational.
      expect(
        lineProblem(const LineDraft(name: 'a', amount: 100, quantity: 3)),
        isNull,
      );
    });

    test('an itemised draft needs lines and a total in range', () {
      expect(
        _draft(kind: ExpenseKind.itemised).problems(),
        contains(DraftProblem.noLines),
      );
      expect(
        _draft(
          kind: ExpenseKind.itemised,
          lines: const [_line],
          adjustment: -300000,
        ).problems(),
        contains(DraftProblem.computedTotal),
      );
    });

    test('payer rules', () {
      expect(_draft(single: null).problems(), [DraftProblem.noPayer]);
      expect(
        _draft(split: true, shares: const [PayerShare('p1', null)]).problems(),
        [DraftProblem.payerAmount],
      );
      expect(
        _draft(split: true, shares: const [PayerShare('p1', 1)]).problems(),
        [DraftProblem.payerSum],
      );
      expect(
        _draft(
          split: true,
          shares: List.generate(21, (i) => PayerShare('p$i', 1)),
        ).problems(),
        [DraftProblem.tooManyPayers],
      );
    });

    test('payers are attending members with an account', () {
      final event = EventDetail.fromJson(
        eventJson(
          attendees: [
            attendeeJson('p1'),
            attendeeJson('p4', kind: 'dependent'),
            attendeeJson('p5', name: null),
          ],
        ),
      );
      expect(eligiblePayers(event).map((a) => a.personId), ['p1']);
    });
  });

  group('request bodies', () {
    test('a lump create has an amount and one payer for all of it', () {
      expect(_draft(title: ' شام ').createBody(formId), {
        'id': formId,
        'title': 'شام',
        'category': 'food',
        'kind': 'lump',
        'amount': 400000,
        'payers': [
          {'person_id': 'p1', 'amount': 400000},
        ],
      });
    });

    test('an itemised body has no total; only updates carry line ids', () {
      final draft = _draft(
        kind: ExpenseKind.itemised,
        lines: const [
          LineDraft(id: 'l1', name: 'کباب', amount: 300000),
          LineDraft(name: 'نان', amount: 10000, quantity: 2, unitPrice: 5000),
        ],
        adjustment: 1000,
      );
      final created = draft.createBody(formId);
      expect(created.containsKey('amount'), isFalse);
      expect((created['lines']! as List).first, {
        'name': 'کباب',
        'amount': 300000,
      });
      final updated = draft.updateBody(4);
      expect(updated['version'], 4);
      expect(updated.containsKey('id'), isFalse);
      expect(updated['adjustment'], 1000);
      expect(updated['lines'], [
        {'id': 'l1', 'name': 'کباب', 'amount': 300000},
        {'name': 'نان', 'amount': 10000, 'quantity': 2, 'unit_price': 5000},
      ]);
      expect(updated['payers'], [
        {'person_id': 'p1', 'amount': 311000},
      ]);
    });

    test('changes() sees an untouched expense as unchanged', () {
      final expense = Expense.fromJson(expenseJson());
      expect(_draft().changes(expense), isFalse);
      expect(_draft(lump: 1).changes(expense), isTrue);
      expect(_draft(single: 'p2').changes(expense), isTrue);
    });
  });
}
