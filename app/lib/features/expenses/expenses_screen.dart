import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/expense_models.dart';
import '../../core/jalali_format.dart';
import '../../expenses/receipt_services.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../events/event_format.dart';
import '../events/event_widgets.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'expense_detail_screen.dart';
import 'expense_form_screen.dart';
import 'expense_format.dart';

/// The expenses of one event and their total. Kept in memory only.
class ExpensesScreen extends ConsumerStatefulWidget {
  const ExpensesScreen({
    required this.groupId,
    required this.eventId,
    required this.eventName,
    super.key,
  });

  final String groupId;
  final String eventId;
  final String eventName;

  @override
  ConsumerState<ExpensesScreen> createState() => _ExpensesScreenState();
}

class _ExpensesScreenState extends ConsumerState<ExpensesScreen> {
  ExpenseList? _list;
  ApiException? _error;
  int _epoch = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final epoch = ++_epoch;
    try {
      final list = await ref
          .read(expensesApiProvider)
          .expenses(widget.groupId, widget.eventId);
      if (!mounted || epoch != _epoch) return;
      setState(() {
        _list = list;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted || epoch != _epoch) return;
      if (e.code == ApiErrorCode.notFound) {
        // The event is gone, or no longer visible.
        showMessage(context, eventErrorText(AppLocalizations.of(context), e));
        // Only this screen: a screen above it closes itself.
        final route = ModalRoute.of(context)!;
        if (route.isCurrent) {
          Navigator.of(context).pop();
        } else {
          Navigator.of(context).removeRoute(route);
        }
        return;
      }
      setState(() => _error = e);
    }
  }

  Future<void> _push(Widget screen) async {
    await Navigator.of(context).push<Object?>(
      MaterialPageRoute(builder: (context) => screen),
    );
    if (mounted) await _load();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final list = _list;
    final error = _error;
    return SecureScreen(
      child: Scaffold(
        appBar: AppBar(title: Text(l10n.expensesTitle(widget.eventName))),
        floatingActionButton: list != null && list.canAdd
            ? FloatingActionButton.extended(
                key: const Key('add-expense'),
                onPressed: () => _push(
                  ExpenseFormScreen(
                    groupId: widget.groupId,
                    eventId: widget.eventId,
                    eventName: widget.eventName,
                  ),
                ),
                icon: const Icon(AppIcons.add),
                label: Text(l10n.addExpense),
              )
            : null,
        body: SafeArea(
          child: RefreshIndicator(
            onRefresh: _load,
            child: ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              // Room under the last card for the button.
              padding: EdgeInsets.all(
                tokens.pageMargin,
              ).copyWith(bottom: 96),
              children: [
                if (error != null) ...[
                  Text(
                    eventErrorText(l10n, error),
                    textAlign: TextAlign.center,
                    style: AppTypography.bodyMd.copyWith(color: scheme.error),
                  ),
                  TextButton(onPressed: _load, child: Text(l10n.retryButton)),
                ],
                if (list == null && error == null)
                  const Center(child: CircularProgressIndicator()),
                if (list != null) ...[
                  _total(context, list),
                  SizedBox(height: tokens.spaceLg),
                  if (list.expenses.isEmpty)
                    Text(l10n.noExpenses, textAlign: TextAlign.center),
                  for (final expense in list.expenses) _item(context, expense),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _total(BuildContext context, ExpenseList list) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Card(
      color: scheme.primaryContainer,
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          children: [
            Text(
              l10n.eventTotal,
              style: AppTypography.labelLg.copyWith(
                color: scheme.onPrimaryContainer,
              ),
            ),
            SizedBox(height: tokens.spaceXs),
            Text(
              moneyText(l10n, list.total),
              key: const Key('expense-total'),
              style: AppTypography.headlineLg.copyWith(
                color: scheme.onPrimaryContainer,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
            Text(
              l10n.expenseCount(localDigits(l10n, '${list.expenseCount}')),
              style: AppTypography.bodySm.copyWith(
                color: scheme.onPrimaryContainer,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _item(BuildContext context, ExpenseSummary expense) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final payers = [
      for (final payer in expense.payers)
        payer.displayName ?? l10n.deletedMember,
    ].join(l10n.listSeparator);
    return Card(
      margin: EdgeInsets.only(bottom: tokens.spaceSm),
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        key: Key('expense-${expense.id}'),
        leading: const IconBadge(icon: AppIcons.expenses),
        title: Text(expense.title, style: AppTypography.titleMd),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              categoryLabel(l10n, expense.category),
              style: AppTypography.bodySm,
            ),
            Text(l10n.paidByNames(payers), style: AppTypography.bodySm),
            Text(
              moneyText(l10n, expense.amount),
              style: AppTypography.labelLg.copyWith(
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
          ],
        ),
        trailing: const Icon(AppIcons.chevron),
        onTap: () => _push(
          ExpenseDetailScreen(
            groupId: widget.groupId,
            eventId: widget.eventId,
            eventName: widget.eventName,
            expenseId: expense.id,
          ),
        ),
      ),
    );
  }
}
