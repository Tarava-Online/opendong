import 'package:dongino/expenses/receipt_services.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';

import 'events.dart';
import 'fakes.dart';
import 'groups.dart';
import 'profile.dart';
import 'test_app.dart';

const expensesPath = '/v1/groups/g1/events/e1/expenses';
const formId = '3f6c1b0e-8d2a-4c55-9a0e-1d2b3c4d5e6f';

Map<String, Object?> payerJson(String id, int amount, {String? name = 'علی'}) =>
    {'person_id': id, 'amount': amount, 'display_name': name};

Map<String, Object?> lineJson(
  String id, {
  String name = 'کباب',
  int amount = 400000,
  int? quantity,
  int? unitPrice,
}) => {
  'id': id,
  'name': name,
  'amount': amount,
  'quantity': quantity,
  'unit_price': unitPrice,
};

Map<String, Object?> receiptJson(
  String id, {
  String? lineId,
  String url = 'https://store.example.org/r1',
  String by = 'p1',
}) => {
  'id': id,
  'line_id': lineId,
  'url': url,
  'width': 100,
  'height': 200,
  'byte_size': 1000,
  'uploaded_by_person_id': by,
  'created_at': '2026-11-26T10:00:00Z',
};

/// An `Expense`, which is also a valid `ExpenseSummary`.
Map<String, Object?> expenseJson({
  String id = 'x1',
  String title = 'شام',
  String category = 'food',
  String kind = 'lump',
  int amount = 400000,
  int adjustment = 0,
  List<Map<String, Object?>>? payers,
  List<Map<String, Object?>> lines = const [],
  List<Map<String, Object?>> receipts = const [],
  int version = 1,
  bool canEdit = true,
  String createdBy = 'p1',
}) => {
  'id': id,
  'title': title,
  'category': category,
  'kind': kind,
  'amount': amount,
  'created_by_person_id': createdBy,
  'created_by_display_name': 'علی',
  'payers': payers ?? [payerJson('p1', amount)],
  'line_count': lines.length,
  'receipt_count': receipts.length,
  'version': version,
  'can_edit': canEdit,
  'created_at': '2026-11-26T10:00:00Z',
  'updated_at': '2026-11-26T10:00:00Z',
  'deleted_at': null,
  'adjustment': adjustment,
  'lines': lines,
  'receipts': receipts,
};

Map<String, Object?> expenseListJson(
  List<Map<String, Object?>> expenses, {
  bool canAdd = true,
}) => {
  'total': expenses.fold<int>(0, (sum, e) => sum + (e['amount']! as int)),
  'expense_count': expenses.length,
  'can_add': canAdd,
  'expenses': expenses,
};

Map<String, Object?> revisionJson(
  int version, {
  String action = 'updated',
  int amount = 400000,
}) => {
  'version': version,
  'action': action,
  'actor_person_id': 'p1',
  'actor_display_name': 'علی',
  'at': '2026-11-26T10:00:00Z',
  'snapshot': {
    'title': 'شام',
    'category': 'food',
    'kind': 'lump',
    'amount': amount,
    'adjustment': 0,
    'payers': [
      {'person_id': 'p1', 'amount': amount},
    ],
    'lines': <Object>[],
    'receipts': <Object>[],
  },
};

/// The whole app with one event and its expenses on a fake server.
///
/// [handler] answers first; reads it leaves alone come from [expenses] and
/// [history].
class ExpenseServer {
  ExpenseServer({this.handler, List<Map<String, Object?>>? expenses})
    : expenses = expenses ?? [];

  final FakeResponse? handler;
  List<Map<String, Object?>> expenses;
  List<Map<String, Object?>> history = [revisionJson(1, action: 'created')];
  bool canAdd = true;
  Map<String, Object?> event = eventJson(
    attendees: [
      attendeeJson('p1', name: 'علی'),
      attendeeJson('p2', name: 'رضا'),
      attendeeJson('p4', name: 'نیکا', kind: 'dependent', bearer: 'p1'),
    ],
  );

  /// What the picker hands out, and what was cleaned up.
  XFile? photo;
  final picked = <PhotoSource>[];
  final discarded = <XFile>[];

  /// Receipt image URLs that were loaded, and those that fail.
  final imageUrls = <String>[];
  final brokenUrls = <String>{};

  final secure = RecordingSecureWindow();

  late final fakes = GroupsFakes((r) {
    final answer = handler?.call(r);
    if (answer != null) return answer;
    if (r.method != 'GET') return null;
    if (r.path == '/v1/groups/g1/events') return jsonBody(200, [event]);
    if (r.path == '/v1/groups/g1/events/e1') return jsonBody(200, event);
    if (r.path == expensesPath) {
      return jsonBody(200, expenseListJson(expenses, canAdd: canAdd));
    }
    for (final expense in expenses) {
      final path = '$expensesPath/${expense['id']}';
      if (r.path == path) return jsonBody(200, expense);
      if (r.path == '$path/history') return jsonBody(200, history);
    }
    if (r.path.startsWith('$expensesPath/')) {
      return errorBody(404, 'not_found');
    }
    return null;
  });

  List<RecordedRequest> get writes => fakes.writes;

  Future<void> openList(WidgetTester tester) async {
    await pumpApp(
      tester,
      overrides: [
        ...fakes.overrides,
        secureWindowProvider.overrideWithValue(secure),
        newExpenseIdProvider.overrideWithValue(() => formId),
        pickPhotoProvider.overrideWithValue((source) async {
          picked.add(source);
          return photo;
        }),
        prepareReceiptProvider.overrideWithValue((_) async => tinyPng),
        discardReceiptFilesProvider.overrideWithValue(
          (file) async => discarded.add(file),
        ),
        receiptImageProvider.overrideWithValue((url) {
          imageUrls.add(url);
          return MemoryImage(
            brokenUrls.contains(url) ? tinyPng.sublist(0, 1) : tinyPng,
          );
        }),
      ],
    );
    await tapVisible(tester, find.byKey(const Key('event-e1')));
    await tapVisible(tester, find.byKey(const Key('expenses-tile')));
  }

  Future<void> openForm(WidgetTester tester) async {
    await openList(tester);
    await tester.tap(find.byKey(const Key('add-expense')));
    await tester.pumpAndSettle();
  }

  Future<void> openDetail(WidgetTester tester, [String id = 'x1']) async {
    await openList(tester);
    await tapVisible(tester, find.byKey(Key('expense-$id')));
  }
}

/// Counts the holders of the screenshot protection.
class RecordingSecureWindow extends SecureWindow {
  int holders = 0;

  @override
  void acquire() => holders++;

  @override
  void release() => holders--;
}

Future<void> type(WidgetTester tester, String key, String text) async {
  final field = find.byKey(Key(key));
  await tester.ensureVisible(field);
  await tester.pumpAndSettle();
  await tester.enterText(field, text);
  await tester.pumpAndSettle();
}

String fieldText(WidgetTester tester, String key) =>
    tester.widget<TextField>(find.byKey(Key(key))).controller!.text;

Future<void> save(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('save-expense')));
  await tester.pumpAndSettle();
}

Future<void> attachPhoto(WidgetTester tester) async {
  await tapVisible(tester, find.byKey(const Key('add-receipt')));
  await tester.tap(find.text('انتخاب از گالری'));
  await tester.pumpAndSettle();
}

ProviderContainer expenseContainer(WidgetTester tester) => containerOf(tester);
