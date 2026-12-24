import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../api/expense_models.dart';
import '../../auth/auth_providers.dart';
import '../../core/jalali_format.dart';
import '../../events/event_providers.dart';
import '../../expenses/expense_draft.dart';
import '../../expenses/expense_save.dart';
import '../../expenses/money.dart';
import '../../expenses/receipt_services.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../events/event_format.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'expense_format.dart';
import 'receipt_widgets.dart';

/// The text fields of one item.
class _LineFields {
  _LineFields(this.number, {this.id});

  /// Identifies the row on screen.
  final int number;

  /// The id of a current line.
  final String? id;
  final name = TextEditingController();
  final amount = TextEditingController();
  final quantity = TextEditingController();
  final unitPrice = TextEditingController();
  bool expanded = false;

  LineDraft get draft => LineDraft(
    id: id,
    name: name.text,
    amount: parseAmount(amount.text),
    quantity: parseAmount(quantity.text),
    unitPrice: parseAmount(unitPrice.text),
  );

  void dispose() {
    name.dispose();
    amount.dispose();
    quantity.dispose();
    unitPrice.dispose();
  }
}

/// Adds an expense, or edits [expense]. Kept in memory only.
class ExpenseFormScreen extends ConsumerStatefulWidget {
  const ExpenseFormScreen({
    required this.groupId,
    required this.eventId,
    required this.eventName,
    this.expense,
    super.key,
  });

  final String groupId;
  final String eventId;
  final String eventName;
  final Expense? expense;

  @override
  ConsumerState<ExpenseFormScreen> createState() => _ExpenseFormScreenState();
}

class _ExpenseFormScreenState extends ConsumerState<ExpenseFormScreen> {
  late final ExpenseSave _save;
  late final String _myPersonId;

  final _title = TextEditingController();
  final _amount = TextEditingController();
  final _adjustment = TextEditingController();
  bool _discount = false;
  ExpenseKind _kind = ExpenseKind.lump;
  ExpenseCategory _category = ExpenseCategory.other;
  final List<_LineFields> _lines = [];
  int _nextLine = 0;

  /// Who may be named; null until the event has arrived.
  List<EventAttendee>? _eligible;
  ApiException? _loadError;
  bool _split = false;
  String? _singlePayer;
  final Set<String> _splitPayers = {};
  final Map<String, TextEditingController> _shares = {};

  /// Newer URLs of stored receipts. Only the URLs: reading the expense for
  /// them must not move the version this form was filled from.
  final Map<String, String> _freshUrls = {};

  bool _busy = false;
  bool _picking = false;

  /// The expense is stored and only receipt requests are left over.
  bool _receiptsLeft = false;

  /// Receipts found stored when their pending photo was taken back: they can
  /// still be removed after a partial save.
  final Set<String> _foundStored = {};
  ApiException? _error;
  DraftProblem? _problem;
  String? _notice;
  bool _closed = false;

  @override
  void initState() {
    super.initState();
    // The screen is only reachable inside a group.
    _myPersonId = ref.read(currentGroupProvider)!.myPersonId;
    final existing = widget.expense;
    _save = ExpenseSave(
      api: ref.read(expensesApiProvider),
      groupId: widget.groupId,
      eventId: widget.eventId,
      myPersonId: _myPersonId,
      existing: existing,
      newId: existing == null ? ref.read(newExpenseIdProvider)() : null,
    );
    _loadEligible();
  }

  bool _filled = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // The digits depend on the language, which needs the context.
    final existing = widget.expense;
    if (!_filled && existing != null) _fill(existing);
    _filled = true;
  }

  @override
  void dispose() {
    _title.dispose();
    _amount.dispose();
    _adjustment.dispose();
    for (final line in _lines) {
      line.dispose();
    }
    for (final share in _shares.values) {
      share.dispose();
    }
    super.dispose();
  }

  bool get _persian => AppLocalizations.of(context).localeName == 'fa';

  String _number(int? value) =>
      value == null ? '' : amountFieldText(value, persian: _persian);

  TextEditingController _share(String personId) =>
      _shares.putIfAbsent(personId, TextEditingController.new);

  /// Shows [expense] in the fields.
  void _fill(Expense expense) {
    _title.text = expense.title;
    _category = expense.category;
    _kind = expense.kind;
    _amount.text = expense.kind == ExpenseKind.lump
        ? _number(expense.amount)
        : '';
    _discount = expense.adjustment < 0;
    _adjustment.text = expense.adjustment == 0
        ? ''
        : _number(expense.adjustment.abs());
    // The old fields are still on screen until the next frame.
    final old = [..._lines];
    WidgetsBinding.instance.addPostFrameCallback((_) {
      for (final line in old) {
        line.dispose();
      }
    });
    _lines.clear();
    for (final line in expense.lines) {
      final fields = _LineFields(_nextLine++, id: line.id)
        ..name.text = line.name
        ..amount.text = _number(line.amount)
        ..quantity.text = _number(line.quantity)
        ..unitPrice.text = _number(line.unitPrice)
        ..expanded = line.quantity != null || line.unitPrice != null;
      _lines.add(fields);
    }
    _fillPayers(expense);
  }

  void _fillPayers(Expense expense) {
    final payers = expense.payers;
    _split = payers.length != 1 || payers.single.amount != expense.amount;
    _singlePayer = _split ? null : payers.single.personId;
    _splitPayers
      ..clear()
      ..addAll([if (_split) ...payers.map((p) => p.personId)]);
    for (final payer in payers) {
      _share(payer.personId).text = _number(payer.amount);
    }
  }

  Future<void> _loadEligible() async {
    if (_loadError != null) setState(() => _loadError = null);
    try {
      final event = await ref
          .read(eventsApiProvider)
          .event(widget.groupId, widget.eventId);
      if (!mounted) return;
      final eligible = eligiblePayers(event);
      final ids = {for (final a in eligible) a.personId};
      setState(() {
        final first = _eligible == null;
        _eligible = eligible;
        // Only this user is chosen without being asked: naming someone as a
        // payer has consequences for them.
        if (first && widget.expense == null && ids.contains(_myPersonId)) {
          _singlePayer = _myPersonId;
        }
        if (!ids.contains(_singlePayer)) _singlePayer = null;
        _splitPayers.retainAll(ids);
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound) {
        return _close(eventErrorText(AppLocalizations.of(context), e));
      }
      setState(() => _loadError = e);
    }
  }

  /// Leaves the form, saying why.
  void _close(String message) {
    if (_closed || !mounted) return;
    _closed = true;
    showMessage(context, message);
    final route = ModalRoute.of(context)!;
    Navigator.of(context)
      ..popUntil((r) => r == route)
      ..pop();
  }

  int get _signedAdjustment {
    final value = parseAmount(_adjustment.text) ?? 0;
    return _discount ? -value : value;
  }

  ExpenseDraft get _draft => ExpenseDraft(
    title: _title.text,
    category: _category,
    kind: _kind,
    lumpAmount: parseAmount(_amount.text),
    lines: [for (final line in _lines) line.draft],
    adjustment: _signedAdjustment,
    split: _split,
    singlePayer: _singlePayer,
    shares: [
      for (final attendee in _eligible ?? const <EventAttendee>[])
        if (_splitPayers.contains(attendee.personId))
          PayerShare(
            attendee.personId,
            parseAmount(_share(attendee.personId).text),
          ),
    ],
  );

  /// Something was typed or chosen: totals change, old messages go.
  void _changed() => setState(() {
    _problem = null;
    _error = null;
  });

  Future<void> _submit() async {
    if (_busy || _picking || _eligible == null) return;
    final draft = _draft;
    final problem = draft.problems().firstOrNull;
    if (problem != null) {
      setState(() => _problem = problem);
      return;
    }
    FocusScope.of(context).unfocus();
    setState(() {
      _busy = true;
      _problem = null;
      _error = null;
      _notice = null;
    });
    // Read here: the session may end while the request runs.
    final session = ref.read(sessionStoreProvider);
    final generation = session.generation;
    try {
      await _save.saveFields(draft);
    } on EarlierSaveFound catch (found) {
      if (!mounted) return;
      if (found.expense.version != 1) {
        // Changed since it was saved: saving what is typed here would undo
        // that, so it is treated like a stale version.
        await _showServerVersion(found.expense);
        if (mounted) {
          setState(() {
            _busy = false;
            _error = const ApiException(ApiErrorCode.staleVersion);
          });
        }
        return;
      }
      setState(() {
        _busy = false;
        _notice = AppLocalizations.of(context).earlierSaveFound;
      });
      return;
    } on ApiException catch (e) {
      await _onSaveError(e);
      return;
    }
    if (widget.expense == null) {
      // The quick form offers this event first.
      await session.saveLastExpensePlace((
        groupId: widget.groupId,
        eventId: widget.eventId,
      ), generation: generation);
    }
    await _syncReceipts();
  }

  Future<void> _onSaveError(ApiException e) async {
    if (!mounted) return;
    final l10n = AppLocalizations.of(context);
    switch (e.code) {
      case ApiErrorCode.notFound:
        // A new expense has no id on the server yet: the event is gone.
        return _close(
          _save.saved == null
              ? eventErrorText(l10n, e)
              : expenseErrorText(l10n, e),
        );
      case ApiErrorCode.notEditable || ApiErrorCode.notExpenseEditor:
        return _close(expenseErrorText(l10n, e));
      case ApiErrorCode.staleVersion:
        try {
          final current = await _save.reload();
          if (!mounted) return;
          await _showServerVersion(current);
        } on ApiException catch (inner) {
          if (!mounted) return;
          if (inner.code == ApiErrorCode.notFound) {
            return _close(expenseErrorText(l10n, inner));
          }
        }
      case ApiErrorCode.invalidPayer:
        // Someone stopped attending: offer the current people.
        await _loadEligible();
      default:
        break;
    }
    if (mounted) {
      setState(() {
        _busy = false;
        _error = e;
      });
    }
  }

  /// Replaces what is typed with the server's expense.
  Future<void> _showServerVersion(Expense current) async {
    setState(() {
      _fill(current);
      _freshUrls.clear();
    });
    // The payers may have changed together with the attendees.
    await _loadEligible();
  }

  /// Takes a pending photo back, after making sure it is not stored already.
  Future<void> _removePending(PendingReceipt pending) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final arrived = await _save.discardUpload(pending);
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = null;
        if (arrived.isNotEmpty) {
          _foundStored.addAll(arrived);
          _notice = AppLocalizations.of(context).receiptAlreadyStored;
        }
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound) {
        return _close(expenseErrorText(AppLocalizations.of(context), e));
      }
      setState(() {
        _busy = false;
        _error = e;
      });
    }
  }

  /// The expense is stored; now its receipts. A failure leaves it stored.
  Future<void> _syncReceipts() async {
    if (!mounted) return;
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    // Someone who may no longer edit (a payer who removed themself) would only
    // be refused: what is pending is dropped, and the message says so.
    final dropped = !_save.saved!.canEdit && _save.hasPendingReceipts;
    try {
      if (!dropped) await _save.syncReceipts();
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound ||
          e.code == ApiErrorCode.notEditable ||
          e.code == ApiErrorCode.notExpenseEditor) {
        return _close(expenseErrorText(AppLocalizations.of(context), e));
      }
      setState(() {
        _busy = false;
        _receiptsLeft = true;
        _error = e;
      });
      return;
    }
    if (!mounted) return;
    _closed = true;
    final l10n = AppLocalizations.of(context);
    showMessage(
      context,
      dropped ? l10n.expenseSavedPhotosDropped : l10n.expenseSaved,
    );
    Navigator.of(context).pop(true);
  }

  Future<void> _addReceipt() async {
    final l10n = AppLocalizations.of(context);
    final source = await choosePhotoSource(context);
    if (source == null || !mounted || _picking) return;
    final pick = ref.read(pickPhotoProvider);
    final prepare = ref.read(prepareReceiptProvider);
    final discard = ref.read(discardReceiptFilesProvider);
    setState(() => _picking = true);
    try {
      final photo = await pick(source);
      if (photo == null) return;
      try {
        // From here on the photo is in memory only.
        final bytes = await prepare(photo);
        if (!mounted || _save.receiptCount >= kMaxReceipts) return;
        setState(() => _save.uploads.add(PendingReceipt(bytes)));
      } finally {
        await discard(photo);
      }
    } on ApiException catch (e) {
      if (mounted) showMessage(context, expenseErrorText(l10n, e));
    } on Exception {
      // No camera app, or the photo could not be read.
      if (mounted) showMessage(context, l10n.photoPickFailed);
    } finally {
      if (mounted) setState(() => _picking = false);
    }
  }

  Future<void> _renewUrls() async {
    try {
      final current = await _save.api.expense(
        widget.groupId,
        widget.eventId,
        _save.expenseId,
      );
      if (!mounted) return;
      setState(() {
        for (final receipt in current.receipts) {
          _freshUrls[receipt.id] = receipt.url;
        }
      });
    } on ApiException {
      // The placeholder stays; saving tells what is wrong.
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final loadError = _loadError;
    return SecureScreen(
      child: PopScope(
        // Leaving in the middle of a save would hide how it ended.
        canPop: !_busy,
        child: Scaffold(
          appBar: AppBar(
            leading: CloseButton(
              onPressed: _busy ? null : () => Navigator.of(context).maybePop(),
            ),
            title: Text(widget.eventName),
          ),
          body: SafeArea(
            child: _eligible == null
                ? Center(
                    child: loadError == null
                        ? const CircularProgressIndicator()
                        : Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(eventErrorText(l10n, loadError)),
                              TextButton(
                                onPressed: _loadEligible,
                                child: Text(l10n.retryButton),
                              ),
                            ],
                          ),
                  )
                : Column(
                    children: [
                      Expanded(
                        child: SingleChildScrollView(
                          padding: EdgeInsets.all(tokens.pageMargin),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: _receiptsLeft
                                ? _savedView(context)
                                : _fields(context, _eligible!),
                          ),
                        ),
                      ),
                      _footer(context),
                    ],
                  ),
          ),
        ),
      ),
    );
  }

  Widget _footer(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final error = _error;
    final problem = _problem;
    final message = problem != null
        ? draftProblemText(l10n, problem)
        : error != null
        ? expenseErrorText(l10n, error)
        : _notice;
    final String label;
    final VoidCallback action;
    if (!_receiptsLeft) {
      label = l10n.saveExpense;
      action = _submit;
    } else if (_save.hasPendingReceipts) {
      label = l10n.retryReceipts;
      action = _syncReceipts;
    } else {
      label = l10n.doneButton;
      action = () => Navigator.of(context).pop(true);
    }
    return Container(
      padding: EdgeInsets.all(tokens.pageMargin),
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLowest,
        border: Border(top: BorderSide(color: scheme.outlineVariant)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (message != null) ...[
            Semantics(
              liveRegion: true,
              child: Text(
                message,
                key: const Key('form-message'),
                textAlign: TextAlign.center,
                style: AppTypography.bodyMd.copyWith(color: scheme.error),
              ),
            ),
            SizedBox(height: tokens.spaceSm),
          ],
          FilledButton(
            key: const Key('save-expense'),
            onPressed: _busy || _picking ? null : action,
            child: _busy
                ? const SizedBox.square(
                    dimension: 20,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : Text(label),
          ),
        ],
      ),
    );
  }

  List<Widget> _savedView(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final saved = _save.saved!;
    return [
      Text(l10n.savedReceiptsPending, style: AppTypography.titleMd),
      SizedBox(height: tokens.spaceSm),
      Text('${saved.title} • ${moneyText(l10n, saved.amount)}'),
      SizedBox(height: tokens.spaceLg),
      _receiptStrip(context, canAdd: false),
    ];
  }

  Widget _label(String text) => Padding(
    padding: const EdgeInsets.only(top: 24, bottom: 8),
    child: Text(text, style: AppTypography.titleMd),
  );

  Widget _amountField({
    required Key key,
    required TextEditingController controller,
    required String label,
    ValueChanged<String>? onChanged,
    bool money = true,
  }) => TextField(
    key: key,
    controller: controller,
    enabled: !_busy,
    keyboardType: TextInputType.number,
    inputFormatters: [AmountInputFormatter(persian: _persian)],
    style: AppTypography.bodyMd.copyWith(
      fontFeatures: const [FontFeature.tabularFigures()],
    ),
    decoration: InputDecoration(
      labelText: label,
      suffixText: money ? AppLocalizations.of(context).tomanUnit : null,
    ),
    onChanged: (value) {
      onChanged?.call(value);
      _changed();
    },
  );

  List<Widget> _fields(BuildContext context, List<EventAttendee> eligible) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return [
      SegmentedButton<ExpenseKind>(
        showSelectedIcon: false,
        key: const Key('expense-kind'),
        segments: [
          ButtonSegment(
            value: ExpenseKind.itemised,
            label: Text(l10n.kindItemised),
          ),
          ButtonSegment(value: ExpenseKind.lump, label: Text(l10n.kindLump)),
        ],
        selected: {_kind},
        onSelectionChanged: _busy
            ? null
            : (selected) {
                _kind = selected.single;
                if (_kind == ExpenseKind.itemised && _lines.isEmpty) {
                  _lines.add(_LineFields(_nextLine++));
                }
                _changed();
              },
      ),
      SizedBox(height: tokens.spaceLg),
      Card(
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
            TextField(
              key: const Key('expense-title'),
              controller: _title,
              enabled: !_busy,
              maxLength: kMaxExpenseText,
              decoration: InputDecoration(labelText: l10n.expenseTitleLabel),
              onChanged: (_) => _changed(),
            ),
            SizedBox(height: tokens.spaceMd),
            if (_kind == ExpenseKind.lump)
              _amountField(
                key: const Key('expense-amount'),
                controller: _amount,
                label: l10n.totalAmountLabel,
              )
            else
              InputDecorator(
                decoration: InputDecoration(labelText: l10n.computedTotalLabel),
                child: Text(
                  moneyText(l10n, _draft.total),
                  key: const Key('computed-total'),
                  style: AppTypography.titleMd,
                ),
              ),
            ],
          ),
        ),
      ),
      if (_kind == ExpenseKind.itemised) ..._lineFields(context),
      _label(l10n.categoryLabel),
      Wrap(
        spacing: tokens.spaceSm,
        children: [
          for (final category in ExpenseCategory.values)
            ChoiceChip(
              key: Key('category-${category.name}'),
              label: Text(categoryLabel(l10n, category)),
              selected: _category == category,
              onSelected: _busy
                  ? null
                  : (_) {
                      _category = category;
                      _changed();
                    },
            ),
        ],
      ),
      ..._payerFields(context, eligible),
      _label(l10n.receiptsSection),
      Card(
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: _receiptStrip(context, canAdd: true),
        ),
      ),
    ];
  }

  /// With a quantity and a unit price the amount follows from them; it can
  /// still be changed, and a mismatch is then pointed out.
  void _multiply(_LineFields line) {
    final quantity = parseAmount(line.quantity.text);
    final unit = parseAmount(line.unitPrice.text);
    if (quantity == null || quantity < 1 || quantity > kMaxQuantity) return;
    if (!isMoney(unit)) return;
    final product = quantity * unit!;
    if (isMoney(product)) line.amount.text = _number(product);
  }

  List<Widget> _lineFields(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return [
      _label(l10n.linesSection),
      for (final (index, line) in _lines.indexed)
        Card(
          key: ValueKey(line.number),
          margin: EdgeInsets.only(bottom: tokens.spaceSm),
          child: Padding(
            padding: EdgeInsets.all(tokens.spaceSm),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  key: Key('line-name-$index'),
                  controller: line.name,
                  enabled: !_busy,
                  decoration: InputDecoration(labelText: l10n.lineNameLabel),
                  onChanged: (_) => _changed(),
                ),
                SizedBox(height: tokens.spaceSm),
                _amountField(
                  key: Key('line-amount-$index'),
                  controller: line.amount,
                  label: l10n.lineAmountLabel,
                ),
                if (line.expanded) ...[
                  SizedBox(height: tokens.spaceSm),
                  Row(
                    children: [
                      Expanded(
                        child: _amountField(
                          key: Key('line-quantity-$index'),
                          controller: line.quantity,
                          label: l10n.quantityLabel,
                          money: false,
                          onChanged: (_) => _multiply(line),
                        ),
                      ),
                      SizedBox(width: tokens.spaceSm),
                      Expanded(
                        flex: 2,
                        child: _amountField(
                          key: Key('line-unit-$index'),
                          controller: line.unitPrice,
                          label: l10n.unitPriceLabel,
                          onChanged: (_) => _multiply(line),
                        ),
                      ),
                    ],
                  ),
                ],
                Row(
                  children: [
                    Expanded(
                      child: Align(
                        alignment: AlignmentDirectional.centerStart,
                        child: line.expanded
                            ? const SizedBox.shrink()
                            : TextButton(
                                key: Key('line-more-$index'),
                                onPressed: () =>
                                    setState(() => line.expanded = true),
                                child: Text(l10n.quantityAndUnit),
                              ),
                      ),
                    ),
                    IconButton(
                      key: Key('line-remove-$index'),
                      tooltip: l10n.removeLine,
                      onPressed: _busy
                          ? null
                          : () {
                              _lines.remove(line);
                              WidgetsBinding.instance.addPostFrameCallback(
                                (_) => line.dispose(),
                              );
                              _changed();
                            },
                      icon: const Icon(AppIcons.delete),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      TextButton.icon(
        key: const Key('add-line'),
        onPressed: _busy || _lines.length >= kMaxLines
            ? null
            : () {
                _lines.add(_LineFields(_nextLine++));
                _changed();
              },
        icon: const Icon(AppIcons.add),
        label: Text(l10n.addLine),
      ),
      _label(l10n.adjustmentLabel),
      SegmentedButton<bool>(
        showSelectedIcon: false,
        segments: [
          ButtonSegment(value: false, label: Text(l10n.adjustmentAdded)),
          ButtonSegment(value: true, label: Text(l10n.adjustmentDiscount)),
        ],
        selected: {_discount},
        onSelectionChanged: _busy
            ? null
            : (selected) {
                _discount = selected.single;
                _changed();
              },
      ),
      SizedBox(height: tokens.spaceSm),
      _amountField(
        key: const Key('expense-adjustment'),
        controller: _adjustment,
        label: l10n.adjustmentAmountLabel,
      ),
    ];
  }

  void _setSplit(bool split) {
    final total = _draft.total;
    _split = split;
    if (split) {
      _splitPayers.clear();
      final single = _singlePayer;
      if (single != null) {
        _splitPayers.add(single);
        _share(single).text = total > 0 ? _number(total) : '';
      }
    } else {
      _singlePayer =
          _splitPayers.contains(_myPersonId)
          ? _myPersonId
          : _splitPayers.firstOrNull;
    }
    _changed();
  }

  List<Widget> _payerFields(
    BuildContext context,
    List<EventAttendee> eligible,
  ) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final remaining = _draft.remaining;
    return [
      _label(l10n.payersSection),
      if (eligible.isEmpty) Text(l10n.noEligiblePayer),
      Wrap(
        spacing: tokens.spaceSm,
        children: [
          for (final attendee in eligible)
            _split
                ? FilterChip(
                    key: Key('payer-${attendee.personId}'),
                    label: Text(attendee.displayName!),
                    selected: _splitPayers.contains(attendee.personId),
                    onSelected: _busy
                        ? null
                        : (on) {
                            if (!on) {
                              _splitPayers.remove(attendee.personId);
                            } else if (_splitPayers.length < kMaxPayers) {
                              _splitPayers.add(attendee.personId);
                              _share(attendee.personId).clear();
                            }
                            _changed();
                          },
                  )
                : ChoiceChip(
                    key: Key('payer-${attendee.personId}'),
                    label: Text(attendee.displayName!),
                    selected: _singlePayer == attendee.personId,
                    onSelected: _busy
                        ? null
                        : (_) {
                            _singlePayer = attendee.personId;
                            _changed();
                          },
                  ),
        ],
      ),
      SwitchListTile(
        key: const Key('split-payers'),
        contentPadding: EdgeInsets.zero,
        title: Text(l10n.severalPayers, style: AppTypography.bodyMd),
        value: _split,
        onChanged: _busy ? null : _setSplit,
      ),
      if (_split) ...[
        for (final attendee in eligible)
          if (_splitPayers.contains(attendee.personId))
            Padding(
              padding: EdgeInsets.only(bottom: tokens.spaceSm),
              child: _amountField(
                key: Key('share-${attendee.personId}'),
                controller: _share(attendee.personId),
                label: l10n.shareOf(attendee.displayName!),
              ),
            ),
        Text(
          remaining == 0
              ? l10n.payersMatch
              : remaining > 0
              ? l10n.payersRemaining(moneyText(l10n, remaining))
              : l10n.payersExceed(moneyText(l10n, -remaining)),
          key: const Key('payers-remaining'),
          style: AppTypography.labelLg.copyWith(
            color: remaining == 0 ? scheme.secondary : scheme.error,
          ),
        ),
      ],
    ];
  }

  Widget _receiptStrip(BuildContext context, {required bool canAdd}) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final stored = [
      for (final r in _save.saved?.receipts ?? const <ExpenseReceipt>[])
        if (!_save.removals.contains(r.id)) r,
    ];
    String label(int index) =>
        l10n.receiptNumber(localDigits(l10n, '${index + 1}'));
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: tokens.spaceSm,
          runSpacing: tokens.spaceSm,
          children: [
            for (final (index, receipt) in stored.indexed)
              ReceiptThumb(
                key: Key('stored-receipt-${receipt.id}'),
                label: label(index),
                // After a partial save, only what was still pending can be
                // taken back, also when it turned out to be stored.
                onRemove:
                    _busy || !(canAdd || _foundStored.contains(receipt.id))
                    ? null
                    : () => setState(() => _save.removals.add(receipt.id)),
                child: ReceiptImage(
                  url: _freshUrls[receipt.id] ?? receipt.url,
                  onExpired: _renewUrls,
                ),
              ),
            for (final (index, pending) in _save.uploads.indexed)
              ReceiptThumb.memory(
                key: ObjectKey(pending),
                bytes: pending.bytes,
                label: label(stored.length + index),
                onRemove: _busy
                    ? null
                    : () => _removePending(pending),
              ),
          ],
        ),
        if (canAdd)
          TextButton.icon(
            key: const Key('add-receipt'),
            onPressed:
                _busy || _picking || _save.receiptCount >= kMaxReceipts
                ? null
                : _addReceipt,
            icon: const Icon(AppIcons.camera),
            label: Text(l10n.addReceipt),
          ),
        Text(l10n.receiptsHint, style: AppTypography.bodySm),
      ],
    );
  }
}
