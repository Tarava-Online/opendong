/// Wire models of the `expenses` tag of `contract/openapi.yaml`.
///
/// They hold names, amounts and presigned URLs: no `toString` on purpose, and
/// nothing of them is ever written to disk. Money is `int`: a fraction in an
/// answer makes the cast fail instead of being rounded.
library;

/// The contract's fixed list.
enum ExpenseCategory {
  food,
  drinks,
  groceries,
  transport,
  fuel,
  accommodation,
  tickets,
  entertainment,
  supplies,
  other;

  /// A category added later is shown as [other].
  static ExpenseCategory fromWire(Object? value) =>
      values.firstWhere((v) => v.name == value, orElse: () => other);
}

enum ExpenseKind {
  lump,
  itemised;

  static ExpenseKind fromWire(Object? value) => values.firstWhere(
    (v) => v.name == value,
    orElse: () => throw const FormatException('unknown expense kind'),
  );
}

/// `ExpenseAction`.
enum ExpenseAction {
  created('created'),
  updated('updated'),
  deleted('deleted'),
  receiptAdded('receipt_added'),
  receiptRemoved('receipt_removed'),
  unknown('');

  const ExpenseAction(this.wire);

  final String wire;

  static ExpenseAction fromWire(Object? value) =>
      values.firstWhere((v) => v.wire == value, orElse: () => unknown);
}

DateTime _instant(Object? value) => DateTime.parse(value! as String);

Map<String, Object?> _map(Object? value) =>
    Map<String, Object?>.from(value! as Map);

List<T> _objects<T>(
  Object? value,
  T Function(Map<String, Object?>) parse,
) => [for (final item in value! as List) parse(_map(item))];

/// `ExpensePayer`, and `ExpensePayerAmount` (no name) in history snapshots.
class ExpensePayer {
  const ExpensePayer({
    required this.personId,
    required this.amount,
    this.displayName,
  });

  factory ExpensePayer.fromJson(Map<String, Object?> json) => ExpensePayer(
    personId: json['person_id']! as String,
    amount: json['amount']! as int,
    displayName: json['display_name'] as String?,
  );

  final String personId;
  final int amount;

  /// Null for a member who left the group or deleted the account.
  final String? displayName;
}

/// `ExpenseLine`.
class ExpenseLine {
  const ExpenseLine({
    required this.id,
    required this.name,
    required this.amount,
    required this.quantity,
    required this.unitPrice,
  });

  factory ExpenseLine.fromJson(Map<String, Object?> json) => ExpenseLine(
    id: json['id']! as String,
    name: json['name']! as String,
    amount: json['amount']! as int,
    quantity: json['quantity'] as int?,
    unitPrice: json['unit_price'] as int?,
  );

  final String id;
  final String name;
  final int amount;
  final int? quantity;
  final int? unitPrice;
}

/// `ExpenseReceipt`.
class ExpenseReceipt {
  const ExpenseReceipt({
    required this.id,
    required this.lineId,
    required this.url,
    required this.uploadedByPersonId,
  });

  factory ExpenseReceipt.fromJson(Map<String, Object?> json) => ExpenseReceipt(
    id: json['id']! as String,
    lineId: json['line_id'] as String?,
    url: json['url']! as String,
    uploadedByPersonId: json['uploaded_by_person_id']! as String,
  );

  final String id;

  /// Null when the receipt belongs to the expense as a whole.
  final String? lineId;

  /// Presigned, valid for a few minutes. Held in memory only; never logged.
  final String url;
  final String uploadedByPersonId;
}

/// `ExpenseSummary`.
class ExpenseSummary {
  ExpenseSummary.fromJson(Map<String, Object?> json)
    : id = json['id']! as String,
      title = json['title']! as String,
      category = ExpenseCategory.fromWire(json['category']),
      kind = ExpenseKind.fromWire(json['kind']),
      amount = json['amount']! as int,
      createdByPersonId = json['created_by_person_id']! as String,
      createdByDisplayName = json['created_by_display_name'] as String?,
      payers = _objects(json['payers'], ExpensePayer.fromJson),
      lineCount = json['line_count']! as int,
      receiptCount = json['receipt_count']! as int,
      version = json['version']! as int,
      canEdit = json['can_edit']! as bool,
      createdAt = _instant(json['created_at']),
      deletedAt = json['deleted_at'] == null
          ? null
          : _instant(json['deleted_at']);

  final String id;
  final String title;
  final ExpenseCategory category;
  final ExpenseKind kind;
  final int amount;
  final String createdByPersonId;
  final String? createdByDisplayName;
  final List<ExpensePayer> payers;
  final int lineCount;
  final int receiptCount;

  /// Sent back with the next update or delete.
  final int version;

  /// What the buttons follow; the server decides on every request.
  final bool canEdit;
  final DateTime createdAt;
  final DateTime? deletedAt;
}

/// `Expense`.
class Expense extends ExpenseSummary {
  Expense.fromJson(super.json)
    : adjustment = json['adjustment']! as int,
      lines = _objects(json['lines'], ExpenseLine.fromJson),
      receipts = _objects(json['receipts'], ExpenseReceipt.fromJson),
      super.fromJson();

  final int adjustment;

  /// Empty for a lump expense.
  final List<ExpenseLine> lines;

  /// Oldest first.
  final List<ExpenseReceipt> receipts;
}

/// `ExpenseList`.
class ExpenseList {
  ExpenseList.fromJson(Map<String, Object?> json)
    : total = json['total']! as int,
      expenseCount = json['expense_count']! as int,
      canAdd = json['can_add']! as bool,
      expenses = _objects(json['expenses'], ExpenseSummary.fromJson);

  /// The live expenses of the event, added up by the server.
  final int total;
  final int expenseCount;
  final bool canAdd;

  /// Newest first.
  final List<ExpenseSummary> expenses;
}

/// `ExpenseSnapshot`.
class ExpenseSnapshot {
  ExpenseSnapshot.fromJson(Map<String, Object?> json)
    : title = json['title']! as String,
      category = ExpenseCategory.fromWire(json['category']),
      kind = ExpenseKind.fromWire(json['kind']),
      amount = json['amount']! as int,
      adjustment = json['adjustment']! as int,
      payers = _objects(json['payers'], ExpensePayer.fromJson),
      lines = _objects(json['lines'], ExpenseLine.fromJson),
      receiptCount = (json['receipts']! as List).length;

  final String title;
  final ExpenseCategory category;
  final ExpenseKind kind;
  final int amount;
  final int adjustment;
  final List<ExpensePayer> payers;
  final List<ExpenseLine> lines;
  final int receiptCount;
}

/// `ExpenseRevision`.
class ExpenseRevision {
  ExpenseRevision.fromJson(Map<String, Object?> json)
    : version = json['version']! as int,
      action = ExpenseAction.fromWire(json['action']),
      actorPersonId = json['actor_person_id']! as String,
      actorDisplayName = json['actor_display_name'] as String?,
      at = _instant(json['at']),
      snapshot = ExpenseSnapshot.fromJson(_map(json['snapshot']));

  final int version;
  final ExpenseAction action;
  final String actorPersonId;
  final String? actorDisplayName;
  final DateTime at;
  final ExpenseSnapshot snapshot;
}

/// One page of `expenseHistory`.
class ExpenseHistoryPage {
  const ExpenseHistoryPage(this.revisions, {this.nextCursor});

  /// Newest first.
  final List<ExpenseRevision> revisions;

  /// The `Next-Cursor` header; null on the last page.
  final String? nextCursor;
}
