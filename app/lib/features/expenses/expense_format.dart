/// How expenses are written out.
library;

import 'package:flutter/widgets.dart';

import '../../api/api_error.dart';
import '../../api/expense_models.dart';
import '../../core/formatting.dart';
import '../../core/jalali_format.dart';
import '../../expenses/expense_draft.dart';
import '../../expenses/money.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../auth/auth_error_text.dart';

/// «۱,۲۵۰,۰۰۰ تومان» / "1,250,000 toman".
String moneyText(AppLocalizations l10n, int amount) => l10n.localeName == 'fa'
    ? formatToman(amount)
    : l10n.tomanAmount(groupThousands(amount));

String categoryLabel(AppLocalizations l10n, ExpenseCategory category) =>
    switch (category) {
      ExpenseCategory.food => l10n.categoryFood,
      ExpenseCategory.drinks => l10n.categoryDrinks,
      ExpenseCategory.groceries => l10n.categoryGroceries,
      ExpenseCategory.transport => l10n.categoryTransport,
      ExpenseCategory.fuel => l10n.categoryFuel,
      ExpenseCategory.accommodation => l10n.categoryAccommodation,
      ExpenseCategory.tickets => l10n.categoryTickets,
      ExpenseCategory.entertainment => l10n.categoryEntertainment,
      ExpenseCategory.supplies => l10n.categorySupplies,
      ExpenseCategory.other => l10n.categoryOther,
    };

IconData categoryIcon(ExpenseCategory category) => switch (category) {
  ExpenseCategory.food => AppIcons.food,
  ExpenseCategory.drinks => AppIcons.drinks,
  ExpenseCategory.groceries => AppIcons.groceries,
  ExpenseCategory.transport => AppIcons.transport,
  ExpenseCategory.fuel => AppIcons.fuel,
  ExpenseCategory.accommodation => AppIcons.accommodation,
  ExpenseCategory.tickets => AppIcons.tickets,
  ExpenseCategory.entertainment => AppIcons.entertainment,
  ExpenseCategory.supplies => AppIcons.supplies,
  ExpenseCategory.other => AppIcons.expenses,
};

String actionLabel(AppLocalizations l10n, ExpenseAction action) =>
    switch (action) {
      ExpenseAction.created => l10n.actionCreated,
      ExpenseAction.updated => l10n.actionUpdated,
      ExpenseAction.deleted => l10n.actionDeleted,
      ExpenseAction.receiptAdded => l10n.actionReceiptAdded,
      ExpenseAction.receiptRemoved => l10n.actionReceiptRemoved,
      ExpenseAction.unknown => l10n.actionUnknown,
    };

/// Jalali day and the phone's clock time.
String momentText(AppLocalizations l10n, DateTime at) {
  final local = at.toLocal();
  final time =
      '${local.hour.toString().padLeft(2, '0')}:'
      '${local.minute.toString().padLeft(2, '0')}';
  final day = DateTime.utc(local.year, local.month, local.day);
  return l10n.dayAndTime(
    formatJalaliDay(l10n, day),
    localDigits(l10n, time),
  );
}

/// On expense screens `not_found` is the expense, or the event around it: the
/// server does not say which.
String expenseErrorText(AppLocalizations l10n, ApiException e) =>
    e.code == ApiErrorCode.notFound
    ? l10n.errorExpenseNotFound
    : authErrorText(l10n, e);

String draftProblemText(AppLocalizations l10n, DraftProblem problem) =>
    switch (problem) {
      DraftProblem.title => l10n.errorInvalidExpenseTitle,
      DraftProblem.amount => l10n.problemAmount,
      DraftProblem.noLines => l10n.problemNoLines,
      DraftProblem.tooManyLines => l10n.problemTooManyLines,
      DraftProblem.lineName => l10n.problemLineName,
      DraftProblem.lineAmount => l10n.problemLineAmount,
      DraftProblem.lineQuantity => l10n.problemLineQuantity,
      DraftProblem.lineUnitPrice => l10n.problemLineUnitPrice,
      DraftProblem.lineProduct => l10n.problemLineProduct,
      DraftProblem.adjustment => l10n.problemAdjustment,
      DraftProblem.computedTotal => l10n.errorInvalidAmount,
      DraftProblem.noPayer => l10n.problemNoPayer,
      DraftProblem.tooManyPayers => l10n.problemTooManyPayers,
      DraftProblem.payerAmount => l10n.problemPayerAmount,
      DraftProblem.payerSum => l10n.errorPayerSumMismatch,
    };
