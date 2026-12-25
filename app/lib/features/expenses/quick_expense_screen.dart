import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../api/expense_models.dart';
import '../../auth/auth_providers.dart';
import '../../events/event_providers.dart';
import '../../expenses/expense_changes.dart';
import '../../expenses/expense_draft.dart';
import '../../expenses/expense_save.dart';
import '../../expenses/money.dart';
import '../../expenses/quick_expense.dart';
import '../../expenses/receipt_services.dart';
import '../../groups/group_providers.dart';
import '../../home_widget/home_widget_opener.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../events/event_format.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'expense_format.dart';

/// The short form behind the home screen widget: the amount is all that has to
/// be typed. Kept in memory only.
class QuickExpenseScreen extends ConsumerStatefulWidget {
  const QuickExpenseScreen({this.category, super.key});

  final ExpenseCategory? category;

  @override
  ConsumerState<QuickExpenseScreen> createState() => _QuickExpenseScreenState();
}

class _QuickExpenseScreenState extends ConsumerState<QuickExpenseScreen> {
  final _amount = TextEditingController();
  final _title = TextEditingController();
  late final QuickFormSlot _slot;
  late final String _expenseId;
  late ExpenseCategory _category = widget.category ?? ExpenseCategory.other;

  /// The open events of every group; null until they have arrived.
  List<QuickTarget>? _targets;
  QuickTarget? _target;
  ApiException? _targetsError;

  /// Who may be named for [_target]; null until its event has arrived.
  List<EventAttendee>? _eligible;
  ApiException? _eventError;
  String? _payer;

  /// Counts event loads: the answer for an event no longer chosen is dropped.
  int _eventLoad = 0;

  ExpenseSave? _save;

  /// A try may have reached the server without an answer: the expense could be
  /// stored already, so it must not be sent to another event.
  bool _unconfirmed = false;
  bool _busy = false;
  String? _message;

  @override
  void initState() {
    super.initState();
    _expenseId = ref.read(newExpenseIdProvider)();
    _slot = ref.read(quickFormSlotProvider)..onTap = _onWidgetTap;
    _loadTargets();
  }

  @override
  void dispose() {
    if (_slot.onTap == _onWidgetTap) _slot.onTap = null;
    _amount.dispose();
    _title.dispose();
    super.dispose();
  }

  void _onWidgetTap(ExpenseCategory? category) {
    if (_busy || category == null) return;
    setState(() => _category = category);
  }

  Future<void> _loadTargets() async {
    setState(() => _targetsError = null);
    final groups = ref.read(groupsControllerProvider).groups ?? const [];
    final api = ref.read(eventsApiProvider);
    try {
      final last = await ref.read(sessionStoreProvider).readLastExpensePlace();
      final lists = await Future.wait([
        for (final group in groups)
          api
              .events(group.id, phases: quickExpensePhases, limit: 100)
              .then(
                (page) => [
                  for (final event in page.events) QuickTarget(group, event),
                ],
              )
              // Not a member any longer: nothing to choose there.
              .onError<ApiException>(
                (_, _) => const <QuickTarget>[],
                test: (e) => e.code == ApiErrorCode.notFound,
              ),
      ]);
      if (!mounted) return;
      final targets = [for (final list in lists) ...list];
      setState(() => _targets = targets);
      final chosen = chooseQuickTarget(targets, last);
      if (chosen != null) _select(chosen);
    } on ApiException catch (e) {
      if (mounted) setState(() => _targetsError = e);
    }
  }

  void _select(QuickTarget target) {
    setState(() {
      _target = target;
      _eligible = null;
      _payer = null;
      _message = null;
      _save = ExpenseSave(
        api: ref.read(expensesApiProvider),
        groupId: target.group.id,
        eventId: target.event.id,
        myPersonId: target.group.myPersonId,
        newId: _expenseId,
      );
    });
    _loadEvent();
  }

  Future<void> _loadEvent() async {
    final target = _target!;
    final load = ++_eventLoad;
    setState(() => _eventError = null);
    try {
      final event = await ref
          .read(eventsApiProvider)
          .event(target.group.id, target.event.id);
      if (!mounted || load != _eventLoad) return;
      final eligible = eligiblePayers(event);
      final ids = {for (final a in eligible) a.personId};
      setState(() {
        _eligible = eligible;
        // Only this user is chosen without being asked: naming someone as a
        // payer has consequences for them.
        if (!ids.contains(_payer)) {
          _payer = ids.contains(target.group.myPersonId)
              ? target.group.myPersonId
              : null;
        }
      });
    } on ApiException catch (e) {
      if (mounted && load == _eventLoad) setState(() => _eventError = e);
    }
  }

  Future<void> _chooseTarget() async {
    final l10n = AppLocalizations.of(context);
    final targets = _targets!;
    final manyGroups = {for (final t in targets) t.group.id}.length > 1;
    final picked = await showModalBottomSheet<QuickTarget>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (context) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          children: [
            for (final target in targets)
              ListTile(
                key: Key('quick-event-${target.event.id}'),
                selected: target.place == _target?.place,
                title: Text(target.event.name),
                subtitle: Text(
                  [
                    if (manyGroups) target.group.name,
                    phaseLabel(l10n, target.event.phase),
                  ].join(' • '),
                ),
                trailing: target.place == _target?.place
                    ? const Icon(AppIcons.check)
                    : null,
                onTap: () => Navigator.of(context).pop(target),
              ),
          ],
        ),
      ),
    );
    if (picked == null || !mounted || picked.place == _target?.place) return;
    _select(picked);
  }

  String _titleText(AppLocalizations l10n) {
    final typed = _title.text.trim();
    if (typed.isNotEmpty) return typed;
    return _category == ExpenseCategory.other
        ? l10n.expenseTitle
        : categoryLabel(l10n, _category);
  }

  void _changed() => setState(() => _message = null);

  Future<void> _submit() async {
    if (_busy) return;
    final l10n = AppLocalizations.of(context);
    final save = _save;
    if (save == null) {
      setState(() => _message = l10n.quickChooseEvent);
      return;
    }
    if (_eligible == null) return;
    final draft = ExpenseDraft(
      title: _titleText(l10n),
      category: _category,
      kind: ExpenseKind.lump,
      lumpAmount: parseAmount(_amount.text),
      singlePayer: _payer,
    );
    final problem = draft.problems().firstOrNull;
    if (problem != null) {
      setState(() => _message = draftProblemText(l10n, problem));
      return;
    }
    // Read here: the session may end while the request runs.
    final session = ref.read(sessionStoreProvider);
    final generation = session.generation;
    final target = _target!;
    setState(() {
      _busy = true;
      _message = null;
    });
    try {
      await save.saveFields(draft);
    } on EarlierSaveFound catch (found) {
      if (!mounted) return;
      // Changed by someone since: saving again would undo that.
      if (found.expense.version != 1) {
        return _close(
          expenseErrorText(
            l10n,
            const ApiException(ApiErrorCode.staleVersion),
          ),
        );
      }
      setState(() {
        _busy = false;
        _unconfirmed = true;
        _message = l10n.earlierSaveFound;
      });
      return;
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.staleVersion) {
        return _close(expenseErrorText(l10n, e));
      }
      setState(() {
        _busy = false;
        _message = e.code == ApiErrorCode.notFound
            ? eventErrorText(l10n, e)
            : expenseErrorText(l10n, e);
        // No answer, or one that does not say whether it was stored.
        _unconfirmed |=
            e.code == ApiErrorCode.network ||
            e.code == ApiErrorCode.unavailable ||
            e.code == ApiErrorCode.unknown;
      });
      // Someone stopped attending: offer the current people.
      if (e.code == ApiErrorCode.invalidPayer) await _loadEvent();
      return;
    }
    await session.saveLastExpensePlace(target.place, generation: generation);
    if (!mounted) return;
    ref.read(expenseChangesProvider.notifier).saved();
    unawaited(ref.read(eventListProvider.notifier).refresh());
    _close(l10n.quickExpenseSaved(target.event.name));
  }

  void _close(String message) {
    showMessage(context, message);
    Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final targets = _targets;
    final error = _targetsError;
    return SecureScreen(
      child: PopScope(
        // Leaving in the middle of a save would hide how it ended.
        canPop: !_busy,
        child: Scaffold(
          appBar: AppBar(
            leading: CloseButton(
              onPressed: _busy ? null : () => Navigator.of(context).maybePop(),
            ),
            title: Text(l10n.quickExpenseTitle),
          ),
          body: SafeArea(
            child: targets != null && targets.isEmpty
                ? Center(
                    child: Padding(
                      padding: EdgeInsets.all(tokens.pageMargin),
                      child: Text(
                        l10n.quickNoEvent,
                        key: const Key('quick-no-event'),
                        textAlign: TextAlign.center,
                      ),
                    ),
                  )
                : Column(
                    children: [
                      Expanded(
                        child: SingleChildScrollView(
                          padding: EdgeInsets.all(tokens.pageMargin),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              if (error != null)
                                _retry(
                                  eventErrorText(l10n, error),
                                  _loadTargets,
                                )
                              else
                                _eventCard(context),
                              SizedBox(height: tokens.spaceLg),
                              ..._fields(context),
                            ],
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

  Widget _retry(String text, VoidCallback onRetry) => Column(
    children: [
      Text(text, textAlign: TextAlign.center),
      TextButton(
        key: const Key('quick-retry'),
        onPressed: onRetry,
        child: Text(AppLocalizations.of(context).retryButton),
      ),
    ],
  );

  /// Always says where the expense goes.
  Widget _eventCard(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final target = _target;
    final loading = _targets == null;
    final canChange =
        !loading && !_busy && !_unconfirmed && _targets!.length > 1;
    return Card(
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        key: const Key('quick-event'),
        leading: const Icon(AppIcons.events),
        title: Text(
          target?.event.name ?? (loading ? '…' : l10n.quickChooseEvent),
          style: AppTypography.titleMd,
        ),
        subtitle: target == null ? null : Text(target.group.name),
        trailing: loading
            ? const SizedBox.square(
                dimension: 20,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            : canChange
            ? const Icon(AppIcons.arrowDropDown)
            : null,
        onTap: canChange ? _chooseTarget : null,
      ),
    );
  }

  List<Widget> _fields(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final eventError = _eventError;
    return [
      TextField(
        key: const Key('quick-amount'),
        controller: _amount,
        autofocus: true,
        enabled: !_busy,
        keyboardType: TextInputType.number,
        textInputAction: TextInputAction.done,
        inputFormatters: [AmountInputFormatter(persian: l10n.localeName == 'fa')],
        style: AppTypography.headlineMd.copyWith(
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
        decoration: InputDecoration(
          labelText: l10n.lineAmountLabel,
          suffixText: l10n.tomanUnit,
        ),
        onChanged: (_) => _changed(),
      ),
      SizedBox(height: tokens.spaceLg),
      Wrap(
        spacing: tokens.spaceSm,
        children: [
          for (final category in ExpenseCategory.values)
            ChoiceChip(
              key: Key('quick-category-${category.name}'),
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
      SizedBox(height: tokens.spaceLg),
      TextField(
        key: const Key('quick-title'),
        controller: _title,
        enabled: !_busy,
        maxLength: kMaxExpenseText,
        decoration: InputDecoration(
          labelText: l10n.quickTitleLabel,
          hintText: _titleText(l10n),
        ),
        onChanged: (_) => _changed(),
      ),
      if (_target != null) ...[
        Padding(
          padding: EdgeInsets.symmetric(vertical: tokens.spaceSm),
          child: Text(l10n.payersSection, style: AppTypography.titleMd),
        ),
        if (eventError != null)
          _retry(eventErrorText(l10n, eventError), _loadEvent)
        else if (_eligible == null)
          const LinearProgressIndicator()
        else if (_eligible!.isEmpty)
          Text(l10n.noEligiblePayer)
        else
          Wrap(
            spacing: tokens.spaceSm,
            children: [
              for (final attendee in _eligible!)
                ChoiceChip(
                  key: Key('quick-payer-${attendee.personId}'),
                  label: Text(attendee.displayName!),
                  selected: _payer == attendee.personId,
                  onSelected: _busy
                      ? null
                      : (_) {
                          _payer = attendee.personId;
                          _changed();
                        },
                ),
            ],
          ),
      ],
    ];
  }

  Widget _footer(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final message = _message;
    // Without an event the button says what is missing.
    final ready =
        _targets != null && (_target == null || _eligible != null) && !_busy;
    return Padding(
      padding: EdgeInsets.all(tokens.pageMargin),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (message != null) ...[
            Semantics(
              liveRegion: true,
              child: Text(
                message,
                key: const Key('quick-message'),
                textAlign: TextAlign.center,
                style: AppTypography.bodyMd.copyWith(color: scheme.error),
              ),
            ),
            SizedBox(height: tokens.spaceSm),
          ],
          FilledButton(
            key: const Key('quick-save'),
            onPressed: ready ? _submit : null,
            child: _busy
                ? const SizedBox.square(
                    dimension: 20,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : Text(l10n.saveExpense),
          ),
        ],
      ),
    );
  }
}
