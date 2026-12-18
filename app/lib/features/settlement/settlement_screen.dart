import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../api/group_models.dart';
import '../../api/ledger_api.dart';
import '../../api/ledger_models.dart';
import '../../core/formatting.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../groups/group_providers.dart';
import '../../ledger/ledger_providers.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../expenses/expense_format.dart';
import '../groups/group_widgets.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'ledger_sheets.dart';
import 'settlement_format.dart';
import 'transfer_receipt.dart';

/// The money tab: own balance, the fund, suggested transfers, payments that
/// wait for an answer, personal debts and the caller's own history. Everything
/// shown here is what the API says the caller may see; nothing is kept on the
/// phone.
class SettlementScreen extends ConsumerWidget {
  const SettlementScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final group = ref.watch(currentGroupProvider);
    final peopleState = ref.watch(groupPeopleProvider);
    final people = peopleState.value;

    Future<void> refresh() async {
      refreshLedger(ref.invalidate);
      ref.invalidate(groupPeopleProvider);
      try {
        await ref.read(myBalanceProvider.future);
      } on Object {
        // Each section shows its own error.
      }
    }

    return Scaffold(
      appBar: AppBar(title: Text(l10n.navSettlement)),
      body: SafeArea(
        child: group == null
            ? Center(child: Text(l10n.ledgerNoGroup))
            : RefreshIndicator(
                onRefresh: refresh,
                child: ListView(
                  physics: const AlwaysScrollableScrollPhysics(),
                  padding: EdgeInsets.all(tokens.pageMargin),
                  children: [
                    BalanceCard(group: group),
                    SizedBox(height: tokens.spaceLg),
                    if (people != null) ...[
                      FundCard(group: group, people: people),
                      SizedBox(height: tokens.spaceLg),
                      const UnfinalizedEventsHint(),
                      SuggestionsSection(group: group, people: people),
                      SizedBox(height: tokens.spaceLg),
                      PendingSection(group: group, people: people),
                      DebtsSection(group: group, people: people),
                      SizedBox(height: tokens.spaceLg),
                      TransfersLink(group: group, people: people),
                      SizedBox(height: tokens.spaceLg),
                      HistorySection(group: group, people: people),
                    ] else if (peopleState.hasError)
                      _SectionError(
                        error: peopleState.error!,
                        onRetry: () => ref.invalidate(groupPeopleProvider),
                      )
                    else
                      const Center(child: CircularProgressIndicator()),
                  ],
                ),
              ),
      ),
    );
  }
}

String _errorText(AppLocalizations l10n, Object error) => authErrorText(
  l10n,
  error is ApiException ? error : const ApiException(ApiErrorCode.unknown),
);

/// A section's error row with a retry.
class _SectionError extends StatelessWidget {
  const _SectionError({required this.error, required this.onRetry});

  final Object error;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Row(
      children: [
        Expanded(
          child: Text(
            _errorText(l10n, error),
            style: AppTypography.bodyMd.copyWith(color: scheme.error),
          ),
        ),
        TextButton(onPressed: onRetry, child: Text(l10n.retryButton)),
      ],
    );
  }
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.text);

  final String text;

  @override
  Widget build(BuildContext context) => Row(
    children: [
      Expanded(child: Text(text, style: AppTypography.headlineMd)),
    ],
  );
}

/// Runs a money action; shows the API's answer on failure and reloads the
/// ledger either way, since a refusal usually means the data had changed.
Future<void> runLedgerAction(
  BuildContext context,
  WidgetRef ref,
  Future<void> Function() action,
) async {
  try {
    await action();
  } on ApiException catch (e) {
    if (context.mounted) showApiError(context, e);
  } finally {
    refreshLedger(ref.invalidate);
  }
}

/// The caller's balance and deposit, and how many items wait for them.
class BalanceCard extends ConsumerWidget {
  const BalanceCard({required this.group, super.key});

  final Group group;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final balance = ref.watch(myBalanceProvider);
    return Card(
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: balance.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => _SectionError(
            error: error,
            onRetry: () => ref.invalidate(myBalanceProvider),
          ),
          data: (mine) {
            if (mine == null) return const SizedBox.shrink();
            final owed = mine.balance > 0;
            final text = mine.balance == 0
                ? l10n.ledgerBalanceZero
                : owed
                ? l10n.ledgerBalanceCredit(moneyText(l10n, mine.balance))
                : l10n.ledgerBalanceDebt(moneyText(l10n, -mine.balance));
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(l10n.ledgerBalanceTitle, style: AppTypography.labelLg),
                SizedBox(height: tokens.spaceXs),
                Text(
                  text,
                  style: AppTypography.headlineMd.copyWith(
                    color: mine.balance == 0
                        ? scheme.onSurface
                        : owed
                        ? scheme.secondary
                        : scheme.error,
                  ),
                ),
                SizedBox(height: tokens.spaceXs),
                _StatementButton(
                  label: l10n.statementDownload,
                  fileStem: 'dongino-statement',
                  fetch: (api, lang) => api.myStatement(group.id, lang: lang),
                ),
                if (mine.waitingForMe > 0) ...[
                  SizedBox(height: tokens.spaceSm),
                  Pill(
                    label: l10n.ledgerWaitingForMe(
                      l10n.localeName == 'fa'
                          ? toPersianDigits('${mine.waitingForMe}')
                          : '${mine.waitingForMe}',
                    ),
                  ),
                ],
              ],
            );
          },
        ),
      ),
    );
  }
}

/// The fund: the caller's deposit, the custodian, and the actions each role has.
class FundCard extends ConsumerWidget {
  const FundCard({required this.group, required this.people, super.key});

  final Group group;
  final List<Person> people;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final names = LedgerNames(l10n, people);
    final fund = ref.watch(fundProvider);
    final api = ref.read(ledgerApiProvider);
    return Card(
      color: scheme.secondaryContainer,
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: fund.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => _SectionError(
            error: error,
            onRetry: () => ref.invalidate(fundProvider),
          ),
          data: (data) {
            if (data == null) return const SizedBox.shrink();
            final me = group.myPersonId;
            final isCustodian = data.custodianPersonId == me;
            final hasCustodian = data.custodianPersonId != null;
            final offered = data.offeredPersonId;
            return DefaultTextStyle.merge(
              style: TextStyle(color: scheme.onSecondaryContainer),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          l10n.fundTitle,
                          style: AppTypography.headlineMd,
                        ),
                      ),
                      // Answer to an offer of the custodian role: two small
                      // icons opposite the title.
                      if (offered == me) ...[
                        IconButton.filled(
                          tooltip: l10n.fundOfferAccept,
                          visualDensity: VisualDensity.compact,
                          onPressed: () => runLedgerAction(
                            context,
                            ref,
                            () => api.acceptCustodianOffer(group.id),
                          ),
                          icon: const Icon(AppIcons.check),
                        ),
                        IconButton.outlined(
                          tooltip: l10n.fundOfferDecline,
                          visualDensity: VisualDensity.compact,
                          onPressed: () => runLedgerAction(
                            context,
                            ref,
                            () => api.deleteCustodianOffer(group.id),
                          ),
                          icon: const Icon(AppIcons.close),
                        ),
                      ],
                      if (group.isAdmin && offered != null && offered != me)
                        IconButton.outlined(
                          tooltip: l10n.fundOfferWithdraw,
                          visualDensity: VisualDensity.compact,
                          onPressed: () => runLedgerAction(
                            context,
                            ref,
                            () => api.deleteCustodianOffer(group.id),
                          ),
                          icon: const Icon(AppIcons.close),
                        ),
                    ],
                  ),
                  SizedBox(height: tokens.spaceXs),
                  Text(
                    l10n.fundMyDeposit(moneyText(l10n, data.myDeposit)),
                    style: AppTypography.headlineMd,
                  ),
                  Text(
                    hasCustodian
                        ? l10n.fundCustodian(names.name(data.custodianPersonId))
                        : l10n.fundNoCustodian,
                    style: AppTypography.bodyMd,
                  ),
                  if (data.overview case final overview?) ...[
                    Text(
                      l10n.fundCash(moneyText(l10n, overview.cash)),
                      style: AppTypography.bodyMd,
                    ),
                    Text(
                      l10n.fundFreeCash(moneyText(l10n, overview.freeCash)),
                      style: AppTypography.bodyMd,
                    ),
                  ],
                  if (offered != null) ...[
                    SizedBox(height: tokens.spaceSm),
                    Text(
                      l10n.fundOfferedTo(names.name(offered)),
                      style: AppTypography.labelLg,
                    ),
                  ],
                  if (isCustodian && data.overview != null) ...[
                    SizedBox(height: tokens.spaceSm),
                    Text(
                      l10n.fundDepositsTitle,
                      style: AppTypography.labelLg,
                    ),
                    for (final deposit in data.overview!.deposits)
                      Text(
                        '${names.name(deposit.personId)}: '
                        '${moneyText(l10n, deposit.deposit)}',
                        style: AppTypography.bodyMd,
                      ),
                  ],
                  SizedBox(height: tokens.spaceSm),
                  // One row: the buttons share the width and shrink their
                  // short labels instead of wrapping to a second line.
                  Row(
                    children: [
                      if (hasCustodian && !isCustodian)
                        _FundAction(
                          filled: true,
                          label: l10n.fundAddDeposit,
                          onPressed: () => _sheet(
                            context,
                            TransferSheet(
                              groupId: group.id,
                              myPersonId: me,
                              sheetKind: TransferSheetKind.deposit,
                              people: people,
                              otherPersonId: data.custodianPersonId,
                              account: data.custodianAccount,
                            ),
                          ),
                        ),
                      if (isCustodian) ...[
                        _FundAction(
                          label: l10n.fundRecordDeposit,
                          onPressed: () => _sheet(
                            context,
                            TransferSheet(
                              groupId: group.id,
                              myPersonId: me,
                              sheetKind: TransferSheetKind.depositReceived,
                              people: people,
                            ),
                          ),
                        ),
                        _FundAction(
                          label: l10n.fundRefund,
                          onPressed: () => _sheet(
                            context,
                            TransferSheet(
                              groupId: group.id,
                              myPersonId: me,
                              sheetKind: TransferSheetKind.refund,
                              people: people,
                            ),
                          ),
                        ),
                      ],
                      if (group.isAdmin && hasCustodian && offered == null)
                        _FundAction(
                          label: l10n.fundOfferCreate,
                          onPressed: () async {
                            final person = await pickCustodianCandidate(
                              context,
                              people,
                              currentCustodianId: data.custodianPersonId,
                            );
                            if (person == null || !context.mounted) return;
                            await runLedgerAction(
                              context,
                              ref,
                              () => api.offerCustodian(group.id, person),
                            );
                          },
                        ),
                    ],
                  ),
                  if (isCustodian)
                    _StatementButton(
                      label: l10n.fundStatementDownload,
                      fileStem: 'dongino-fund-statement',
                      fetch: (api, lang) =>
                          api.fundStatement(group.id, lang: lang),
                    ),
                ],
              ),
            );
          },
        ),
      ),
    );
  }
}

/// Downloads a statement and hands it to the "save as" screen. The bytes stay
/// in memory: nothing is written anywhere the user did not choose.
class _StatementButton extends ConsumerStatefulWidget {
  const _StatementButton({
    required this.label,
    required this.fileStem,
    required this.fetch,
  });

  final String label;
  final String fileStem;
  final Future<Uint8List> Function(LedgerApi api, String lang) fetch;

  @override
  ConsumerState<_StatementButton> createState() => _StatementButtonState();
}

class _StatementButtonState extends ConsumerState<_StatementButton> {
  bool _busy = false;

  Future<void> _download() async {
    if (_busy) return;
    final l10n = AppLocalizations.of(context);
    final api = ref.read(ledgerApiProvider);
    final save = ref.read(saveFileProvider);
    final now = DateTime.now();
    String two(int n) => n.toString().padLeft(2, '0');
    final name =
        '${widget.fileStem}-${now.year}-${two(now.month)}-${two(now.day)}.pdf';
    setState(() => _busy = true);
    try {
      final bytes = await widget.fetch(api, l10n.localeName);
      if (!mounted) return;
      final saved = await save(name, bytes);
      if (saved && mounted) showMessage(context, l10n.statementSaved);
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    } on Exception {
      // The save screen or the chosen storage failed.
      if (mounted) showMessage(context, l10n.statementSaveFailed);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Align(
    alignment: AlignmentDirectional.centerStart,
    child: TextButton.icon(
      onPressed: _busy ? null : _download,
      icon: const Icon(AppIcons.download),
      label: Text(widget.label),
    ),
  );
}

/// A compact action of the fund card. Equal width, one line, so that up to
/// three of them fit in a row.
class _FundAction extends StatelessWidget {
  const _FundAction({
    required this.label,
    required this.onPressed,
    this.filled = false,
  });

  final String label;
  final VoidCallback onPressed;
  final bool filled;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final scheme = Theme.of(context).colorScheme;
    const style = ButtonStyle(
      visualDensity: VisualDensity.compact,
      minimumSize: WidgetStatePropertyAll(Size(0, 40)),
      padding: WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 8)),
    );
    final text = FittedBox(
      fit: BoxFit.scaleDown,
      child: Text(label, maxLines: 1, softWrap: false),
    );
    return Expanded(
      child: Padding(
        padding: EdgeInsetsDirectional.only(end: tokens.spaceSm),
        child: filled
            ? FilledButton(
                // On the fund card the deposit button is green.
                style: style.copyWith(
                  backgroundColor: WidgetStatePropertyAll(scheme.secondary),
                  foregroundColor: WidgetStatePropertyAll(scheme.onSecondary),
                ),
                onPressed: onPressed,
                child: text,
              )
            : OutlinedButton(style: style, onPressed: onPressed, child: text),
      ),
    );
  }
}

Future<void> _sheet(BuildContext context, Widget child) =>
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (context) => child,
    );

/// Events that are not finalized yet: why a share is not in the suggestions.
/// Nothing shows while there are none, or when the list cannot be loaded.
class UnfinalizedEventsHint extends ConsumerWidget {
  const UnfinalizedEventsHint({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final events = ref.watch(unfinalizedEventsProvider).value;
    if (events == null || events.isEmpty) return const SizedBox.shrink();
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.only(bottom: tokens.spaceLg),
      child: Card(
        color: scheme.surfaceContainerHighest,
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                l10n.settlementUnfinalizedTitle,
                style: AppTypography.titleMd,
              ),
              SizedBox(height: tokens.spaceXs),
              Text(
                l10n.settlementUnfinalizedNote,
                style: AppTypography.bodySm.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
              for (final EventSummary event in events.take(3))
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  dense: true,
                  title: Text(event.name),
                  trailing: const Icon(AppIcons.chevron),
                  onTap: () => context.push(AppRoutes.event(event.id)),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

/// The suggested transfers that concern the caller.
class SuggestionsSection extends ConsumerWidget {
  const SuggestionsSection({
    required this.group,
    required this.people,
    super.key,
  });

  final Group group;
  final List<Person> people;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final names = LedgerNames(l10n, people);
    final plan = ref.watch(settlementProvider);
    final me = group.myPersonId;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _SectionTitle(l10n.settlementTitle),
        SizedBox(height: tokens.spaceSm),
        plan.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => _SectionError(
            error: error,
            onRetry: () => ref.invalidate(settlementProvider),
          ),
          data: (data) {
            if (data == null) return const SizedBox.shrink();
            if (data.transfers.isEmpty) {
              return Text(
                l10n.settlementEmpty,
                style: AppTypography.bodyMd.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              );
            }
            return Column(
              children: [
                // What concerns other people first, the own household last.
                for (final transfer in [
                  ...data.transfers.where((t) => !t.household),
                  ...data.transfers.where((t) => t.household),
                ])
                  _SuggestionCard(
                    group: group,
                    people: people,
                    names: names,
                    transfer: transfer,
                    me: me,
                  ),
              ],
            );
          },
        ),
      ],
    );
  }
}

class _SuggestionCard extends StatelessWidget {
  const _SuggestionCard({
    required this.group,
    required this.people,
    required this.names,
    required this.transfer,
    required this.me,
  });

  final Group group;
  final List<Person> people;
  final LedgerNames names;
  final SettlementTransfer transfer;
  final String me;

  @override
  Widget build(BuildContext context) {
    final l10n = names.l10n;
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final from = transfer.from;
    final to = transfer.to;
    final iPay = from.kind == PartyKind.member && from.personId == me;
    final iReceive = to.kind == PartyKind.member && to.personId == me;
    final fundPayout = from.kind == PartyKind.fund && to.kind == PartyKind.member;

    final title = iPay
        ? l10n.settlementYouPay(names.party(to))
        : iReceive
        ? l10n.settlementPaysYou(names.party(from))
        : l10n.settlementMemberToMember(names.party(from), names.party(to));

    final household = transfer.household;
    final (String label, TransferSheetKind sheetKind, String? other)? action =
        iPay && to.kind == PartyKind.member
        ? (l10n.settlementRecordPayment, TransferSheetKind.pay, to.personId)
        : iReceive && from.kind == PartyKind.member
        ? (l10n.settlementRecordReceipt, TransferSheetKind.receive, from.personId)
        : fundPayout
        ? (l10n.ledgerPayoutTitle, TransferSheetKind.payout, to.personId)
        : null;

    return Card(
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(child: Text(title, style: AppTypography.titleMd)),
                Text(
                  moneyText(l10n, transfer.amount),
                  style: AppTypography.labelLg.copyWith(
                    color: household
                        ? scheme.onSurfaceVariant
                        : iPay
                        ? scheme.error
                        : scheme.secondary,
                  ),
                ),
              ],
            ),
            if (household) ...[
              SizedBox(height: tokens.spaceSm),
              Text(
                l10n.settlementHouseholdNote,
                style: AppTypography.bodyMd.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
            ],
            if (action != null) ...[
              SizedBox(height: tokens.spaceSm),
              Align(
                alignment: AlignmentDirectional.centerEnd,
                child: FilledButton(
                  // Paying is the main action; recording what others paid
                  // is the quieter one.
                  style: iPay && !household
                      ? null
                      : FilledButton.styleFrom(
                          backgroundColor: scheme.surfaceContainer,
                          foregroundColor: scheme.primary,
                        ),
                  onPressed: () => _sheet(
                    context,
                    TransferSheet(
                      groupId: group.id,
                      myPersonId: me,
                      sheetKind: action.$2,
                      people: people,
                      otherPersonId: action.$3,
                      initialAmount: transfer.amount,
                      // Set by the API for a payment to a member and for the
                      // custodian's payout; null when the caller is paid.
                      account: iPay || fundPayout ? transfer.payeeAccount : null,
                    ),
                  ),
                  child: Text(
                    // Who receives confirms at once, so their button keeps
                    // saying that they record a receipt.
                    household && iPay
                        ? l10n.settlementHouseholdRecord
                        : action.$1,
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Transfers that wait for an answer: the confirmer confirms or rejects, the
/// creator may withdraw.
class PendingSection extends ConsumerWidget {
  const PendingSection({required this.group, required this.people, super.key});

  final Group group;
  final List<Person> people;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final names = LedgerNames(l10n, people);
    final api = ref.read(ledgerApiProvider);
    final page = ref.watch(pendingTransfersProvider);
    if (page.hasError && !page.hasValue) {
      return Padding(
        padding: EdgeInsets.only(bottom: tokens.spaceLg),
        child: _SectionError(
          error: page.error!,
          onRetry: () => ref.invalidate(pendingTransfersProvider),
        ),
      );
    }
    final pending = page.value?.transfers ?? const <Transfer>[];
    if (pending.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: EdgeInsets.only(bottom: tokens.spaceLg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _SectionTitle(l10n.pendingTitle),
          SizedBox(height: tokens.spaceSm),
          for (final transfer in pending)
            Card(
              child: Padding(
                padding: EdgeInsets.all(tokens.spaceLg),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${transferKindLabel(l10n, transfer.kind)} · '
                      '${transferParties(names, transfer)}',
                      style: AppTypography.titleMd,
                    ),
                    Text(
                      moneyText(l10n, transfer.amount),
                      style: AppTypography.bodyMd,
                    ),
                    if (transfer.note case final note?) Text(note),
                    TransferReceiptButtons(
                      key: ValueKey(transfer.id),
                      groupId: group.id,
                      transfer: transfer,
                    ),
                    SizedBox(height: tokens.spaceSm),
                    Wrap(
                      spacing: tokens.spaceSm,
                      children: [
                        if (transfer.canConfirm)
                          FilledButton(
                            onPressed: () => runLedgerAction(
                              context,
                              ref,
                              () => api.confirmTransfer(group.id, transfer.id),
                            ),
                            child: Text(l10n.ledgerActionConfirm),
                          ),
                        if (transfer.canConfirm)
                          OutlinedButton(
                            onPressed: () => runLedgerAction(
                              context,
                              ref,
                              () => api.rejectTransfer(group.id, transfer.id),
                            ),
                            child: Text(l10n.ledgerActionReject),
                          ),
                        if (transfer.canCancel)
                          OutlinedButton(
                            onPressed: () => runLedgerAction(
                              context,
                              ref,
                              () => api.cancelTransfer(group.id, transfer.id),
                            ),
                            child: Text(l10n.ledgerActionCancel),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// Personal debts between the caller and other members.
class DebtsSection extends ConsumerWidget {
  const DebtsSection({required this.group, required this.people, super.key});

  final Group group;
  final List<Person> people;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final names = LedgerNames(l10n, people);
    final api = ref.read(ledgerApiProvider);
    final debts = ref.watch(debtsProvider);
    final waiting = ref.watch(pendingDebtsProvider);
    final me = group.myPersonId;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _SectionTitle(l10n.debtsTitle),
        Align(
          alignment: AlignmentDirectional.centerStart,
          child: TextButton.icon(
            onPressed: () => _sheet(
              context,
              DebtSheet(groupId: group.id, myPersonId: me, people: people),
            ),
            icon: const Icon(AppIcons.add),
            label: Text(l10n.debtAdd),
          ),
        ),
        SizedBox(height: tokens.spaceXs),
        debts.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => _SectionError(
            error: error,
            onRetry: () => ref.invalidate(debtsProvider),
          ),
          data: (page) {
            // The ones that wait for an answer come from their own request, so
            // an old one is never cut off by newer rows.
            final items = [
              ...?waiting.value?.debts,
              for (final debt in page?.debts ?? const <Debt>[])
                if (debt.status != LedgerStatus.pending) debt,
            ];
            if (waiting.hasError && !waiting.hasValue) {
              return _SectionError(
                error: waiting.error!,
                onRetry: () => ref.invalidate(pendingDebtsProvider),
              );
            }
            if (items.isEmpty) {
              return Text(
                l10n.debtNone,
                style: AppTypography.bodyMd.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              );
            }
            return Column(
              children: [
                for (final debt in items)
                  Card(
                    child: Padding(
                      padding: EdgeInsets.all(tokens.spaceLg),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              Expanded(
                                child: Text(
                                  debt.debtorPersonId == me
                                      ? l10n.debtLineIOwe(
                                          names.name(debt.creditorPersonId),
                                        )
                                      : l10n.debtLineOwedToMe(
                                          names.name(debt.debtorPersonId),
                                        ),
                                  style: AppTypography.titleMd,
                                ),
                              ),
                              Text(
                                moneyText(l10n, debt.amount),
                                style: AppTypography.labelLg.copyWith(
                                  color: debt.debtorPersonId == me
                                      ? scheme.error
                                      : scheme.secondary,
                                ),
                              ),
                            ],
                          ),
                          Text(
                            ledgerStatusLabel(l10n, debt.status),
                            style: AppTypography.bodySm.copyWith(
                              color: scheme.onSurfaceVariant,
                            ),
                          ),
                          if (debt.note case final note?) Text(note),
                          if (debt.canAccept || debt.canCancel) ...[
                            SizedBox(height: tokens.spaceSm),
                            Wrap(
                              spacing: tokens.spaceSm,
                              children: [
                                if (debt.canAccept)
                                  FilledButton(
                                    onPressed: () => runLedgerAction(
                                      context,
                                      ref,
                                      () => api.acceptDebt(group.id, debt.id),
                                    ),
                                    child: Text(l10n.ledgerActionAccept),
                                  ),
                                if (debt.canAccept)
                                  OutlinedButton(
                                    onPressed: () => runLedgerAction(
                                      context,
                                      ref,
                                      () => api.rejectDebt(group.id, debt.id),
                                    ),
                                    child: Text(l10n.ledgerActionReject),
                                  ),
                                if (debt.canCancel)
                                  OutlinedButton(
                                    onPressed: () => runLedgerAction(
                                      context,
                                      ref,
                                      () => api.cancelDebt(group.id, debt.id),
                                    ),
                                    child: Text(l10n.ledgerActionCancel),
                                  ),
                              ],
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
              ],
            );
          },
        ),
      ],
    );
  }
}

/// The caller's own journal lines, newest first, a page at a time.
class HistorySection extends ConsumerStatefulWidget {
  const HistorySection({required this.group, required this.people, super.key});

  final Group group;
  final List<Person> people;

  @override
  ConsumerState<HistorySection> createState() => _HistorySectionState();
}

class _HistorySectionState extends ConsumerState<HistorySection> {
  LedgerLinePage? _base;
  List<MyLedgerLine> _more = [];
  String? _cursor;
  bool _loadingMore = false;
  Object? _moreError;

  Future<void> _loadMore() async {
    final cursor = _cursor;
    if (cursor == null || _loadingMore) return;
    setState(() {
      _loadingMore = true;
      _moreError = null;
    });
    try {
      final page = await ref
          .read(ledgerApiProvider)
          .myEntries(widget.group.id, limit: ledgerPageSize, cursor: cursor);
      if (!mounted) return;
      setState(() {
        _more = [..._more, ...page.lines];
        // A page that adds nothing ends the list: otherwise "show more" would
        // ask forever.
        _cursor = page.lines.isEmpty || page.nextCursor == cursor
            ? null
            : page.nextCursor;
        _loadingMore = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _loadingMore = false;
        _moreError = e;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final entries = ref.watch(myEntriesProvider);
    final names = LedgerNames(l10n, widget.people);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _SectionTitle(l10n.historyTitle),
        SizedBox(height: tokens.spaceSm),
        entries.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => _SectionError(
            error: error,
            onRetry: () => ref.invalidate(myEntriesProvider),
          ),
          data: (page) {
            if (page == null) return const SizedBox.shrink();
            if (!identical(page, _base)) {
              // A new first page (refresh, other group): start over.
              _base = page;
              _more = [];
              _cursor = page.nextCursor;
            }
            final lines = [...page.lines, ..._more];
            if (lines.isEmpty) {
              return Text(
                l10n.historyEmpty,
                style: AppTypography.bodyMd.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              );
            }
            return Column(
              children: [
                for (final line in lines)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(lineTitle(l10n, line)),
                    subtitle: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        if (lineParties(names, line) case final parties?)
                          Text(parties),
                        Text(formatDay(l10n, line.createdAt)),
                      ],
                    ),
                    trailing: Text(
                      moneyText(l10n, line.amount),
                      style: AppTypography.labelLg.copyWith(
                        color: line.amount < 0 ? scheme.error : scheme.secondary,
                      ),
                    ),
                  ),
                if (_moreError case final error?)
                  Text(
                    _errorText(l10n, error),
                    style: AppTypography.bodyMd.copyWith(color: scheme.error),
                  ),
                if (_cursor != null)
                  TextButton(
                    onPressed: _loadingMore ? null : _loadMore,
                    child: _loadingMore
                        ? const SizedBox.square(
                            dimension: 20,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : Text(l10n.historyMore),
                  ),
              ],
            );
          },
        ),
      ],
    );
  }
}
