import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/expense_models.dart';
import '../../api/group_models.dart';
import '../../core/jalali_format.dart';
import '../../expenses/receipt_services.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../groups/group_widgets.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'expense_form_screen.dart';
import 'expense_format.dart';
import 'receipt_widgets.dart';

/// One expense: items, payers, receipts and who changed it. Kept in memory
/// only.
class ExpenseDetailScreen extends ConsumerStatefulWidget {
  const ExpenseDetailScreen({
    required this.groupId,
    required this.eventId,
    required this.eventName,
    required this.expenseId,
    super.key,
  });

  final String groupId;
  final String eventId;
  final String eventName;
  final String expenseId;

  @override
  ConsumerState<ExpenseDetailScreen> createState() =>
      _ExpenseDetailScreenState();
}

class _ExpenseDetailScreenState extends ConsumerState<ExpenseDetailScreen> {
  static const int _historyPage = 20;

  Expense? _expense;
  ApiException? _loadError;

  /// Only for the names in the history.
  List<Person> _people = const [];

  List<ExpenseRevision>? _history;
  String? _historyCursor;
  ApiException? _historyError;
  bool _historyBusy = false;

  /// Changes with every reload of the history: older pages are dropped.
  int _historyEpoch = 0;

  bool _busy = false;

  /// The expense turned out to be gone and the screen is closing.
  bool _left = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (_left) return;
    try {
      final expense = await ref
          .read(expensesApiProvider)
          .expense(widget.groupId, widget.eventId, widget.expenseId);
      if (!mounted) return;
      setState(() {
        _expense = expense;
        _loadError = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound) return _close(e);
      setState(() => _loadError = e);
      return;
    }
    await Future.wait([_loadPeople(), _loadHistory(first: true)]);
  }

  Future<void> _loadPeople() async {
    try {
      final people = await ref.read(groupsApiProvider).people(widget.groupId);
      if (mounted) setState(() => _people = people);
    } on ApiException {
      // Names in the history fall back to what the expense itself says.
    }
  }

  Future<void> _loadHistory({required bool first}) async {
    if (_left || (!first && _historyBusy)) return;
    final epoch = first ? ++_historyEpoch : _historyEpoch;
    final cursor = first ? null : _historyCursor;
    setState(() {
      _historyBusy = true;
      _historyError = null;
    });
    try {
      final page = await ref
          .read(expensesApiProvider)
          .history(
            widget.groupId,
            widget.eventId,
            widget.expenseId,
            limit: _historyPage,
            cursor: cursor,
          );
      if (!mounted || epoch != _historyEpoch) return;
      final shown = first
          ? const <ExpenseRevision>[]
          : _history ?? const <ExpenseRevision>[];
      final known = {for (final r in shown) r.version};
      final added = [
        for (final r in page.revisions)
          if (!known.contains(r.version)) r,
      ];
      setState(() {
        _history = [...shown, ...added];
        // A page that adds nothing ends the list.
        _historyCursor = added.isEmpty || page.nextCursor == cursor
            ? null
            : page.nextCursor;
        _historyBusy = false;
      });
    } on ApiException catch (e) {
      if (!mounted || epoch != _historyEpoch) return;
      _historyBusy = false;
      if (e.code == ApiErrorCode.notFound) return _close(e);
      // An unusable cursor: start over.
      if (e.code == ApiErrorCode.invalidCursor && !first) {
        return _loadHistory(first: true);
      }
      setState(() => _historyError = e);
    }
  }

  /// Back to the list, saying why.
  void _close(ApiException e) {
    if (_left) return;
    _left = true;
    showMessage(context, expenseErrorText(AppLocalizations.of(context), e));
    // A screen above this one (the viewer) goes too.
    final route = ModalRoute.of(context)!;
    Navigator.of(context)
      ..popUntil((r) => r == route)
      ..pop();
  }

  Future<void> _edit(Expense expense) async {
    await Navigator.of(context).push<Object?>(
      MaterialPageRoute(
        builder: (context) => ExpenseFormScreen(
          groupId: widget.groupId,
          eventId: widget.eventId,
          eventName: widget.eventName,
          expense: expense,
        ),
      ),
    );
    if (mounted) await _load();
  }

  Future<void> _delete(Expense expense) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(expensesApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.deleteExpenseQuestion,
      body: l10n.deleteExpenseNote,
      confirmLabel: l10n.deleteExpense,
    );
    if (!confirmed || !mounted || _busy) return;
    setState(() => _busy = true);
    try {
      await api.delete(
        widget.groupId,
        widget.eventId,
        expense.id,
        version: expense.version,
      );
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound) return _close(e);
      showMessage(context, expenseErrorText(l10n, e));
      // Someone else changed it, or the caller may no longer: show it as is.
      await _load();
      if (mounted) setState(() => _busy = false);
      return;
    }
    if (!mounted) return;
    _left = true;
    showMessage(context, l10n.expenseDeleted);
    Navigator.of(context).pop();
  }

  /// New receipt URLs; they are valid for a few minutes only.
  Future<List<ExpenseReceipt>?> _refreshReceipts() async {
    if (!mounted || _left) return null;
    try {
      final expense = await ref
          .read(expensesApiProvider)
          .expense(widget.groupId, widget.eventId, widget.expenseId);
      if (!mounted) return null;
      setState(() => _expense = expense);
      return expense.receipts;
    } on ApiException catch (e) {
      if (mounted && e.code == ApiErrorCode.notFound) _close(e);
      return null;
    }
  }

  void _view(ExpenseReceipt receipt, String? caption) {
    Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (context) => ReceiptViewerScreen(
          url: receipt.url,
          caption: caption,
          renew: () async => (await _refreshReceipts())
              ?.where((r) => r.id == receipt.id)
              .firstOrNull
              ?.url,
        ),
      ),
    );
  }

  String _name(AppLocalizations l10n, String personId, [String? known]) {
    if (known != null) return known;
    final person = _people.where((p) => p.id == personId).firstOrNull;
    if (person != null) return personName(l10n, person);
    final payer = _expense?.payers
        .where((p) => p.personId == personId)
        .firstOrNull;
    return payer?.displayName ?? l10n.unknownPerson;
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final expense = _expense;
    final error = _loadError;
    return SecureScreen(
      child: Scaffold(
        appBar: AppBar(
          title: Text(l10n.expenseTitle),
          actions: [
            if (expense != null && expense.canEdit) ...[
              IconButton(
                key: const Key('edit-expense'),
                tooltip: l10n.editExpense,
                onPressed: _busy ? null : () => _edit(expense),
                icon: const Icon(AppIcons.edit),
              ),
              IconButton(
                key: const Key('delete-expense'),
                tooltip: l10n.deleteExpense,
                onPressed: _busy ? null : () => _delete(expense),
                icon: const Icon(AppIcons.delete),
              ),
            ],
          ],
        ),
        body: SafeArea(
          child: RefreshIndicator(
            onRefresh: _load,
            child: SingleChildScrollView(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: EdgeInsets.all(tokens.pageMargin),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (error != null) ...[
                    Text(
                      expenseErrorText(l10n, error),
                      textAlign: TextAlign.center,
                      style: AppTypography.bodyMd.copyWith(color: scheme.error),
                    ),
                    TextButton(onPressed: _load, child: Text(l10n.retryButton)),
                  ],
                  if (expense == null && error == null)
                    const Center(child: CircularProgressIndicator()),
                  if (expense != null) ...[
                    _header(context, expense),
                    if (expense.kind == ExpenseKind.itemised)
                      ..._lines(context, expense),
                    ..._payers(context, expense),
                    ..._receipts(context, expense),
                    ..._historySection(context),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _section(BuildContext context, String title) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.only(
        top: tokens.spaceSection,
        bottom: tokens.spaceSm,
      ),
      child: Text(title, style: AppTypography.titleMd),
    );
  }

  Widget _row(String start, String end, {String? below}) => ListTile(
    dense: true,
    title: Text(start, style: AppTypography.bodyMd),
    subtitle: below == null ? null : Text(below, style: AppTypography.bodySm),
    trailing: Text(end, style: AppTypography.labelLg),
  );

  Widget _header(BuildContext context, Expense expense) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Card(
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          children: [
            Text(expense.title, style: AppTypography.headlineMd),
            Text(
              categoryLabel(l10n, expense.category),
              style: AppTypography.bodySm,
            ),
            SizedBox(height: tokens.spaceSm),
            Text(
              moneyText(l10n, expense.amount),
              style: AppTypography.headlineLg,
            ),
            Text(
              l10n.recordedBy(
                expense.createdByDisplayName ?? l10n.deletedMember,
              ),
              style: AppTypography.bodySm,
            ),
          ],
        ),
      ),
    );
  }

  String? _lineDetail(AppLocalizations l10n, ExpenseLine line) {
    final quantity = line.quantity;
    final unit = line.unitPrice;
    final parts = [
      if (quantity != null)
        l10n.quantityValue(localDigits(l10n, '$quantity')),
      if (unit != null) l10n.unitPriceValue(moneyText(l10n, unit)),
    ];
    return parts.isEmpty ? null : parts.join(' • ');
  }

  List<Widget> _lines(BuildContext context, Expense expense) {
    final l10n = AppLocalizations.of(context);
    return [
      _section(context, l10n.linesSection),
      Card(
        child: Column(
          children: [
            for (final line in expense.lines)
              _row(
                line.name,
                moneyText(l10n, line.amount),
                below: _lineDetail(l10n, line),
              ),
            if (expense.adjustment != 0)
              _row(
                expense.adjustment > 0
                    ? l10n.adjustmentAdded
                    : l10n.adjustmentDiscount,
                moneyText(l10n, expense.adjustment),
              ),
          ],
        ),
      ),
    ];
  }

  List<Widget> _payers(BuildContext context, Expense expense) {
    final l10n = AppLocalizations.of(context);
    return [
      _section(context, l10n.payersSection),
      Card(
        child: Column(
          children: [
            for (final payer in expense.payers)
              _row(
                payer.displayName ?? l10n.deletedMember,
                moneyText(l10n, payer.amount),
              ),
          ],
        ),
      ),
    ];
  }

  List<Widget> _receipts(BuildContext context, Expense expense) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return [
      _section(context, l10n.receiptsSection),
      if (expense.receipts.isEmpty) Text(l10n.noReceipts),
      Wrap(
        spacing: tokens.spaceSm,
        runSpacing: tokens.spaceSm,
        children: [
          for (final (index, receipt) in expense.receipts.indexed)
            ReceiptThumb(
              key: Key('receipt-${receipt.id}'),
              label: l10n.receiptNumber(localDigits(l10n, '${index + 1}')),
              onTap: () => _view(
                receipt,
                expense.lines
                    .where((line) => line.id == receipt.lineId)
                    .firstOrNull
                    ?.name,
              ),
              child: ReceiptImage(
                url: receipt.url,
                onExpired: _refreshReceipts,
              ),
            ),
        ],
      ),
    ];
  }

  List<Widget> _historySection(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final history = _history;
    final error = _historyError;
    return [
      _section(context, l10n.historySection),
      for (final revision in history ?? const <ExpenseRevision>[])
        _revision(context, revision),
      if (error != null) ...[
        Text(
          expenseErrorText(l10n, error),
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.error),
        ),
        TextButton(
          onPressed: () => _loadHistory(first: history == null),
          child: Text(l10n.retryButton),
        ),
      ],
      if (_historyBusy)
        const Center(child: CircularProgressIndicator())
      else if (error == null && _historyCursor != null)
        TextButton(
          key: const Key('history-more'),
          onPressed: () => _loadHistory(first: false),
          child: Text(l10n.loadMore),
        ),
    ];
  }

  Widget _revision(BuildContext context, ExpenseRevision revision) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final snapshot = revision.snapshot;
    return Card(
      margin: EdgeInsets.only(bottom: tokens.spaceSm),
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        key: Key('revision-${revision.version}'),
        shape: const Border(),
        title: Text(
          l10n.revisionTitle(
            actionLabel(l10n, revision.action),
            _name(l10n, revision.actorPersonId, revision.actorDisplayName),
          ),
          style: AppTypography.bodyMd,
        ),
        subtitle: Text(
          '${momentText(l10n, revision.at)} • '
          '${moneyText(l10n, snapshot.amount)}',
          style: AppTypography.bodySm,
        ),
        children: [
          _row(snapshot.title, categoryLabel(l10n, snapshot.category)),
          for (final line in snapshot.lines)
            _row(
              line.name,
              moneyText(l10n, line.amount),
              below: _lineDetail(l10n, line),
            ),
          if (snapshot.adjustment != 0)
            _row(
              snapshot.adjustment > 0
                  ? l10n.adjustmentAdded
                  : l10n.adjustmentDiscount,
              moneyText(l10n, snapshot.adjustment),
            ),
          for (final payer in snapshot.payers)
            _row(
              l10n.paidByNames(_name(l10n, payer.personId)),
              moneyText(l10n, payer.amount),
            ),
          _row(
            l10n.receiptsSection,
            localDigits(l10n, '${snapshot.receiptCount}'),
          ),
        ],
      ),
    );
  }
}
