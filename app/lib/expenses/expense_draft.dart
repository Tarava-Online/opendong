/// The contents of the expense form and the rules they must meet before they
/// are sent. The server stays the authority; these catch mistakes early.
/// Integers only.
library;

import '../api/event_models.dart';
import '../api/expense_models.dart';
import '../api/group_models.dart';
import 'money.dart';

const int kMaxExpenseText = 64;
const int kMaxLines = 100;
const int kMaxPayers = 20;
const int kMaxQuantity = 100000;
const int kMaxReceipts = 5;

/// One item as typed. A null number is an empty field.
class LineDraft {
  const LineDraft({
    this.id,
    this.name = '',
    this.amount,
    this.quantity,
    this.unitPrice,
  });

  factory LineDraft.of(ExpenseLine line) => LineDraft(
    id: line.id,
    name: line.name,
    amount: line.amount,
    quantity: line.quantity,
    unitPrice: line.unitPrice,
  );

  /// The id of a current line: sending it keeps the line and its receipts.
  final String? id;
  final String name;
  final int? amount;
  final int? quantity;
  final int? unitPrice;
}

/// The payment of one chosen payer when several paid.
class PayerShare {
  const PayerShare(this.personId, this.amount);

  final String personId;
  final int? amount;
}

enum DraftProblem {
  title,
  amount,
  noLines,
  tooManyLines,
  lineName,
  lineAmount,
  lineQuantity,
  lineUnitPrice,
  lineProduct,
  adjustment,
  computedTotal,
  noPayer,
  tooManyPayers,
  payerAmount,
  payerSum,
}

bool isMoney(int? value) =>
    value != null && value >= kMinMoney && value <= kMaxMoney;

/// 1..64 characters after trimming, without control or bidi override
/// characters (ZWNJ and ZWJ are fine).
bool isValidExpenseText(String value) {
  final text = value.trim();
  final length = text.runes.length;
  return length >= 1 &&
      length <= kMaxExpenseText &&
      !text.runes.any(
        (rune) =>
            rune < 0x20 ||
            (rune >= 0x7F && rune <= 0x9F) ||
            (rune >= 0x202A && rune <= 0x202E) ||
            (rune >= 0x2066 && rune <= 0x2069),
      );
}

DraftProblem? lineProblem(LineDraft line) {
  if (!isValidExpenseText(line.name)) return DraftProblem.lineName;
  if (!isMoney(line.amount)) return DraftProblem.lineAmount;
  final quantity = line.quantity;
  if (quantity != null && (quantity < 1 || quantity > kMaxQuantity)) {
    return DraftProblem.lineQuantity;
  }
  final unit = line.unitPrice;
  if (unit != null && !isMoney(unit)) return DraftProblem.lineUnitPrice;
  // At most 10^17: far inside a 64-bit integer.
  if (quantity != null && unit != null && quantity * unit != line.amount) {
    return DraftProblem.lineProduct;
  }
  return null;
}

class ExpenseDraft {
  const ExpenseDraft({
    required this.title,
    required this.category,
    required this.kind,
    this.lumpAmount,
    this.lines = const [],
    this.adjustment = 0,
    this.split = false,
    this.singlePayer,
    this.shares = const [],
  });

  final String title;
  final ExpenseCategory category;
  final ExpenseKind kind;

  /// The total of a [ExpenseKind.lump] expense.
  final int? lumpAmount;
  final List<LineDraft> lines;

  /// Signed: tax and service are positive, a discount negative.
  final int adjustment;

  /// Several payers with an amount each; otherwise [singlePayer] paid it all.
  final bool split;
  final String? singlePayer;
  final List<PayerShare> shares;

  /// The lines entered so far plus the adjustment, or the typed total. An
  /// empty field counts as nothing.
  int get total {
    if (kind == ExpenseKind.lump) return lumpAmount ?? 0;
    return lines.fold(0, (sum, line) => sum + (line.amount ?? 0)) + adjustment;
  }

  int get paid => split
      ? shares.fold(0, (sum, share) => sum + (share.amount ?? 0))
      : (singlePayer == null ? 0 : total);

  /// What the payers still have to cover; negative when they cover too much.
  int get remaining => total - paid;

  /// The first problem of each part of the form, in the order shown.
  List<DraftProblem> problems() {
    final found = <DraftProblem>[];
    if (!isValidExpenseText(title)) found.add(DraftProblem.title);
    var totalIsSound = true;
    if (kind == ExpenseKind.lump) {
      if (!isMoney(lumpAmount)) {
        found.add(DraftProblem.amount);
        totalIsSound = false;
      }
    } else {
      if (lines.isEmpty) {
        found.add(DraftProblem.noLines);
        totalIsSound = false;
      } else if (lines.length > kMaxLines) {
        found.add(DraftProblem.tooManyLines);
        totalIsSound = false;
      }
      final bad = lines.map(lineProblem).nonNulls.firstOrNull;
      if (bad != null) {
        found.add(bad);
        totalIsSound = false;
      }
      if (adjustment.abs() > kMaxMoney) {
        found.add(DraftProblem.adjustment);
        totalIsSound = false;
      } else if (totalIsSound && !isMoney(total)) {
        found.add(DraftProblem.computedTotal);
        totalIsSound = false;
      }
    }
    final count = split ? shares.length : (singlePayer == null ? 0 : 1);
    if (count == 0) {
      found.add(DraftProblem.noPayer);
    } else if (count > kMaxPayers) {
      found.add(DraftProblem.tooManyPayers);
    } else if (split && shares.any((s) => !isMoney(s.amount))) {
      found.add(DraftProblem.payerAmount);
    } else if (totalIsSound && remaining != 0) {
      found.add(DraftProblem.payerSum);
    }
    return found;
  }

  /// The fields shared by create and update. Only for a draft without
  /// [problems]. [lineIds] is false for a create, which has none.
  Map<String, Object?> _fields({required bool lineIds}) => {
    'title': title.trim(),
    'category': category.name,
    'kind': kind.name,
    if (kind == ExpenseKind.lump)
      'amount': lumpAmount
    else ...{
      'lines': [
        for (final line in lines)
          {
            if (lineIds && line.id != null) 'id': line.id,
            'name': line.name.trim(),
            'amount': line.amount,
            'quantity': ?line.quantity,
            'unit_price': ?line.unitPrice,
          },
      ],
      'adjustment': adjustment,
    },
    'payers': [
      if (split)
        for (final share in shares)
          {'person_id': share.personId, 'amount': share.amount}
      else
        {'person_id': singlePayer, 'amount': total},
    ],
  };

  /// `ExpenseCreate`.
  Map<String, Object?> createBody(String id) => {
    'id': id,
    ..._fields(lineIds: false),
  };

  /// `ExpenseUpdate`.
  Map<String, Object?> updateBody(int version) => {
    'version': version,
    ..._fields(lineIds: true),
  };

  /// Whether sending this draft would change anything in [expense].
  bool changes(Expense expense) {
    if (title.trim() != expense.title ||
        category != expense.category ||
        kind != expense.kind ||
        total != expense.amount) {
      return true;
    }
    if (kind == ExpenseKind.itemised) {
      if (adjustment != expense.adjustment ||
          lines.length != expense.lines.length) {
        return true;
      }
      for (var i = 0; i < lines.length; i++) {
        final a = lines[i];
        final b = expense.lines[i];
        if (a.id != b.id ||
            a.name.trim() != b.name ||
            a.amount != b.amount ||
            a.quantity != b.quantity ||
            a.unitPrice != b.unitPrice) {
          return true;
        }
      }
    }
    final sent = {
      if (split)
        for (final share in shares) share.personId: share.amount
      else
        singlePayer: total,
    };
    return sent.length != expense.payers.length ||
        expense.payers.any((p) => sent[p.personId] != p.amount);
  }
}

/// Who may be named as a payer: attending members with an account. A
/// dependent has none; a deleted account has no name.
List<EventAttendee> eligiblePayers(EventDetail event) => [
  for (final attendee in event.attendees)
    if (attendee.kind == PersonKind.member && attendee.displayName != null)
      attendee,
];
