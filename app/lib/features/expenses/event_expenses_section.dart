import 'package:flutter/material.dart';

import '../../api/api_error.dart';
import '../../api/expense_models.dart';
import '../../core/jalali_format.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../events/event_format.dart';
import '../events/event_widgets.dart';
import '../events/hub_widgets.dart';
import 'expense_format.dart';

/// The expenses of an event on its screen: total, add button and one card each.
class EventExpensesSection extends StatelessWidget {
  const EventExpensesSection({
    required this.list,
    required this.error,
    required this.onRetry,
    required this.onAdd,
    required this.onOpen,
    super.key,
  });

  /// Null until fetched, and after a failure.
  final ExpenseList? list;
  final ApiException? error;
  final VoidCallback onRetry;
  final VoidCallback onAdd;
  final void Function(ExpenseSummary expense) onOpen;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final list = this.list;
    final error = this.error;
    return Column(
      key: const Key('event-expenses'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        HubSectionTitle(
          title: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(l10n.purchasesTitle, style: AppTypography.titleMd),
              if (list != null)
                Text(
                  moneyText(l10n, list.total),
                  key: const Key('expense-total'),
                  style: AppTypography.bodySm.copyWith(
                    color: scheme.onSurfaceVariant,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
            ],
          ),
          action: list != null && list.canAdd
              ? FilledButton.icon(
                  key: const Key('add-expense'),
                  onPressed: onAdd,
                  icon: const Icon(AppIcons.add, size: 18),
                  label: Text(l10n.logExpense),
                )
              : null,
        ),
        if (error != null) ...[
          Text(
            eventErrorText(l10n, error),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd.copyWith(color: scheme.error),
          ),
          TextButton(
            key: const Key('retry-expenses'),
            onPressed: onRetry,
            child: Text(l10n.retryButton),
          ),
        ],
        if (list == null && error == null)
          const Center(child: CircularProgressIndicator()),
        if (list != null && list.expenses.isEmpty)
          Padding(
            padding: EdgeInsets.all(tokens.spaceMd),
            child: Text(l10n.noExpenses, textAlign: TextAlign.center),
          ),
        for (final expense in list?.expenses ?? const <ExpenseSummary>[])
          _ExpenseCard(expense: expense, onTap: () => onOpen(expense)),
      ],
    );
  }
}

class _ExpenseCard extends StatelessWidget {
  const _ExpenseCard({required this.expense, required this.onTap});

  final ExpenseSummary expense;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final payers = [
      for (final payer in expense.payers)
        payer.displayName ?? l10n.deletedMember,
    ].join(l10n.listSeparator);
    final extras = [
      if (expense.lineCount > 0)
        l10n.itemCount(localDigits(l10n, '${expense.lineCount}')),
      if (expense.receiptCount > 0) l10n.hasReceipt,
    ];
    final muted = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    return Card(
      margin: EdgeInsets.only(bottom: tokens.spaceSm),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        key: Key('expense-${expense.id}'),
        onTap: onTap,
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Row(
            children: [
              IconBadge(icon: categoryIcon(expense.category)),
              SizedBox(width: tokens.spaceMd),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(expense.title, style: AppTypography.titleMd),
                    Text(l10n.paidByNames(payers), style: muted),
                    Text(
                      [categoryLabel(l10n, expense.category), ...extras]
                          .join(' • '),
                      style: muted,
                    ),
                  ],
                ),
              ),
              SizedBox(width: tokens.spaceSm),
              _Amount(text: moneyText(l10n, expense.amount)),
            ],
          ),
        ),
      ),
    );
  }
}

/// An amount with its unit under it, so that the title keeps its width.
class _Amount extends StatelessWidget {
  const _Amount({required this.text});

  /// As [moneyText] writes it: the number, a space and the unit.
  final String text;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final cut = text.lastIndexOf(' ');
    return Semantics(
      label: text,
      excludeSemantics: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Text(
            cut < 0 ? text : text.substring(0, cut),
            style: AppTypography.labelLg.copyWith(
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
          if (cut >= 0)
            Text(
              text.substring(cut + 1),
              style: AppTypography.bodySm.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
        ],
      ),
    );
  }
}
