import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Changes when the quick form has saved an expense, so that a screen that was
/// already open under it fetches its list again.
final expenseChangesProvider = NotifierProvider<ExpenseChanges, int>(
  ExpenseChanges.new,
);

class ExpenseChanges extends Notifier<int> {
  @override
  int build() => 0;

  void saved() => state++;
}
