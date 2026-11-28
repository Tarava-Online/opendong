/// Saving an expense with its receipt photos. A receipt belongs to an existing
/// expense, so this is several requests; the state kept here lets a retry
/// continue where it stopped, without a second expense or a second copy of a
/// photo. Everything is held in memory only.
library;

import 'dart:typed_data';

import '../api/api_error.dart';
import '../api/expense_models.dart';
import '../api/expenses_api.dart';
import 'expense_draft.dart';

/// A photo waiting to be uploaded.
class PendingReceipt {
  PendingReceipt(this.bytes);

  final Uint8List bytes;

  /// An upload was sent and its outcome is not known: the server may have the
  /// photo already.
  bool _unconfirmed = false;
}

/// The create was refused with `expense_id_conflict`, and the expense found
/// under that id is this user's own: an earlier try had saved it, but its
/// answer was lost (and the form has changed since). A version above 1 means
/// it was changed after that save, perhaps by someone else.
class EarlierSaveFound implements Exception {
  const EarlierSaveFound(this.expense);

  final Expense expense;
}

class ExpenseSave {
  /// For a new expense pass the [newId] made once for the form; for an edit
  /// pass the [existing] expense.
  ExpenseSave({
    required this.api,
    required this.groupId,
    required this.eventId,
    required this.myPersonId,
    String? newId,
    Expense? existing,
  }) : assert((newId == null) != (existing == null)),
       expenseId = existing?.id ?? newId!,
       saved = existing;

  final ExpensesApi api;
  final String groupId;
  final String eventId;
  final String myPersonId;

  /// The same for every try.
  final String expenseId;

  /// The expense as the server last answered; null until it exists.
  Expense? saved;

  final List<PendingReceipt> uploads = [];

  /// Ids of stored receipts to remove on save.
  final Set<String> removals = {};

  bool get hasPendingReceipts => uploads.isNotEmpty || removals.isNotEmpty;

  /// Receipts the expense will have once everything pending is done.
  int get receiptCount =>
      (saved?.receipts.where((r) => !removals.contains(r.id)).length ?? 0) +
      uploads.length;

  /// Creates the expense, or updates it when [draft] changed something.
  Future<void> saveFields(ExpenseDraft draft) async {
    final current = saved;
    if (current == null) {
      await _create(draft);
    } else if (draft.changes(current)) {
      saved = await api.update(
        groupId,
        eventId,
        expenseId,
        draft.updateBody(current.version),
      );
    }
  }

  Future<void> _create(ExpenseDraft draft) async {
    try {
      saved = await api.create(groupId, eventId, draft.createBody(expenseId));
    } on ApiException catch (e) {
      if (e.code != ApiErrorCode.expenseIdConflict) rethrow;
      final Expense found;
      try {
        found = await api.expense(groupId, eventId, expenseId);
      } on ApiException catch (inner) {
        // Deleted meanwhile: the conflict is what there is to say.
        if (inner.code == ApiErrorCode.notFound) throw e;
        rethrow;
      }
      if (found.createdByPersonId != myPersonId) rethrow;
      saved = found;
      throw EarlierSaveFound(found);
    }
  }

  /// Reads the expense again after `stale_version`. Removals of receipts that
  /// are gone already are forgotten.
  Future<Expense> reload() async {
    final expense = await api.expense(groupId, eventId, expenseId);
    saved = expense;
    removals.retainAll({for (final r in expense.receipts) r.id});
    return expense;
  }

  /// Removes and uploads what is pending, one request at a time. Throws at
  /// the first failure; what is done stays done.
  Future<void> syncReceipts() async {
    for (final id in [...removals]) {
      try {
        saved = await api.deleteReceipt(groupId, eventId, expenseId, id);
      } on ApiException catch (e) {
        if (e.code != ApiErrorCode.notFound) rethrow;
        // Gone already, unless the whole expense is: then this throws.
        saved = await api.expense(groupId, eventId, expenseId);
        if (saved!.receipts.any((r) => r.id == id)) rethrow;
      }
      removals.remove(id);
    }
    while (uploads.isNotEmpty) {
      await _upload(uploads.first);
    }
  }

  /// Takes a pending photo back. One whose upload outcome is unknown may be on
  /// the server, so the expense is read first. Returns the ids of the receipts
  /// found that way: they are stored ones now, and removing them takes a
  /// request. When the read fails this throws and the photo stays pending.
  Future<Set<String>> discardUpload(PendingReceipt receipt) async {
    final arrived = receipt._unconfirmed
        ? await _confirm(receipt)
        : <String>{};
    uploads.remove(receipt);
    return arrived;
  }

  /// Reads the expense to settle an unknown upload outcome: the ids of this
  /// user's receipts that are new since the last answer.
  Future<Set<String>> _confirm(PendingReceipt receipt) async {
    final known = {for (final r in saved!.receipts) r.id};
    final current = await api.expense(groupId, eventId, expenseId);
    saved = current;
    receipt._unconfirmed = false;
    return {
      for (final r in current.receipts)
        if (!known.contains(r.id) && r.uploadedByPersonId == myPersonId) r.id,
    };
  }

  Future<void> _upload(PendingReceipt receipt) async {
    if (receipt._unconfirmed && (await _confirm(receipt)).isNotEmpty) {
      uploads.remove(receipt);
      return;
    }
    try {
      saved = await api.addReceipt(groupId, eventId, expenseId, receipt.bytes);
    } on ApiException catch (e) {
      // No answer, or one that does not say whether the photo was stored.
      receipt._unconfirmed =
          e.code == ApiErrorCode.network ||
          e.code == ApiErrorCode.unavailable ||
          e.code == ApiErrorCode.unknown;
      rethrow;
    }
    uploads.remove(receipt);
  }
}
