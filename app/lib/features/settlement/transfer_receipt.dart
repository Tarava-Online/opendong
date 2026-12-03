/// The optional receipt photo of a transfer (ADR-0007): picking one, the
/// buttons of a transfer row, and the list of all transfers the caller may
/// see, where a confirmed one keeps its photo within reach.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../api/ledger_api.dart';
import '../../api/ledger_models.dart';
import '../../auth/auth_providers.dart';
import '../../expenses/receipt_services.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../expenses/expense_format.dart';
import '../expenses/receipt_widgets.dart';
import '../groups/group_widgets.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'settlement_format.dart';

/// Asks for a source, picks a photo and reads it into memory; the picked file
/// is deleted. Null when the user gave up or it failed (the reason is shown).
Future<Uint8List?> pickTransferReceipt(
  BuildContext context,
  WidgetRef ref,
) async {
  final l10n = AppLocalizations.of(context);
  final messenger = ScaffoldMessenger.of(context);
  final pick = ref.read(pickPhotoProvider);
  final prepare = ref.read(prepareReceiptProvider);
  final discard = ref.read(discardReceiptFilesProvider);
  final source = await choosePhotoSource(context);
  if (source == null) return null;
  try {
    final photo = await pick(source);
    if (photo == null) return null;
    try {
      return await prepare(photo);
    } finally {
      await discard(photo);
    }
  } on ApiException catch (e) {
    _say(messenger, authErrorText(l10n, e));
  } on Exception {
    // No camera app, or the photo could not be read.
    _say(messenger, l10n.photoPickFailed);
  }
  return null;
}

void _say(ScaffoldMessengerState messenger, String message) {
  if (!messenger.mounted) return;
  messenger
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(message)));
}

/// Why the server refused a receipt, in words that fit a transfer.
String transferReceiptErrorText(AppLocalizations l10n, ApiException e) =>
    switch (e.code) {
      ApiErrorCode.notEditable => l10n.transferReceiptClosed,
      ApiErrorCode.limitReached => l10n.transferReceiptExists,
      _ => authErrorText(l10n, e),
    };

/// View, attach and remove, as far as the API allows each for this transfer.
/// Give it a key of the transfer's id inside a list.
class TransferReceiptButtons extends ConsumerStatefulWidget {
  const TransferReceiptButtons({
    required this.groupId,
    required this.transfer,
    this.onChanged,
    super.key,
  });

  final String groupId;
  final Transfer transfer;

  /// The transfer after a change the server accepted.
  final ValueChanged<Transfer>? onChanged;

  @override
  ConsumerState<TransferReceiptButtons> createState() =>
      _TransferReceiptButtonsState();
}

class _TransferReceiptButtonsState
    extends ConsumerState<TransferReceiptButtons> {
  bool _busy = false;

  Future<void> _view() async {
    final l10n = AppLocalizations.of(context);
    final messenger = ScaffoldMessenger.of(context);
    final navigator = Navigator.of(context);
    final container = ProviderScope.containerOf(context, listen: false);
    final api = ref.read(ledgerApiProvider);
    final groupId = widget.groupId;
    final transferId = widget.transfer.id;
    setState(() => _busy = true);
    try {
      final receipt = await api.transferReceipt(groupId, transferId);
      if (!mounted) return;
      // Not awaited: the row is done once the photo is on screen.
      unawaited(
        navigator.push<void>(
          MaterialPageRoute(
            builder: (context) => ReceiptViewerScreen(
              url: receipt.url,
              renew: () => _freshUrl(api, groupId, transferId),
            ),
          ),
        ),
      );
    } on ApiException catch (e) {
      _say(messenger, authErrorText(l10n, e));
      // Removed since the list was read.
      if (e.code == ApiErrorCode.notFound) _reload(container);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  static Future<String?> _freshUrl(
    LedgerApi api,
    String groupId,
    String transferId,
  ) async {
    try {
      return (await api.transferReceipt(groupId, transferId)).url;
    } on ApiException {
      // The placeholder stays.
      return null;
    }
  }

  void _reload(ProviderContainer container) {
    refreshLedger(container.invalidate);
    container.invalidate(allTransfersProvider);
  }

  Future<void> _attach() async {
    final l10n = AppLocalizations.of(context);
    final bytes = await pickTransferReceipt(context, ref);
    if (bytes == null || !mounted) return;
    // A decided transfer keeps its photo for good: say so first.
    if (widget.transfer.status != LedgerStatus.pending) {
      final sure = await confirmDialog(
        context,
        title: l10n.transferReceiptAdd,
        body: l10n.transferReceiptFinal,
        confirmLabel: l10n.transferReceiptAdd,
      );
      if (!sure || !mounted) return;
    }
    await _change(
      (api) => api.addTransferReceipt(widget.groupId, widget.transfer.id, bytes),
      done: l10n.transferReceiptAdded,
    );
  }

  Future<void> _remove() async {
    final l10n = AppLocalizations.of(context);
    final receiptId = widget.transfer.receiptId;
    if (receiptId == null) return;
    final sure = await confirmDialog(
      context,
      title: l10n.transferReceiptRemove,
      confirmLabel: l10n.transferReceiptRemove,
    );
    if (!sure || !mounted) return;
    await _change(
      (api) => api.deleteTransferReceipt(
        widget.groupId,
        widget.transfer.id,
        receiptId,
      ),
      done: l10n.transferReceiptRemoved,
    );
  }

  /// The row may leave the screen while the request runs: nothing here needs
  /// it afterwards.
  Future<void> _change(
    Future<Transfer> Function(LedgerApi api) request, {
    required String done,
  }) async {
    final l10n = AppLocalizations.of(context);
    final messenger = ScaffoldMessenger.of(context);
    final container = ProviderScope.containerOf(context, listen: false);
    final api = ref.read(ledgerApiProvider);
    final onChanged = widget.onChanged;
    setState(() => _busy = true);
    try {
      final transfer = await request(api);
      _say(messenger, done);
      onChanged?.call(transfer);
      refreshLedger(container.invalidate);
    } on ApiException catch (e) {
      // A refusal or a lost answer: read again what is really there.
      _say(messenger, transferReceiptErrorText(l10n, e));
      _reload(container);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final transfer = widget.transfer;
    final hasPhoto = transfer.receiptId != null;
    final canAdd = transfer.canAddReceipt;
    final canRemove = hasPhoto && transfer.canRemoveReceipt;
    if (!hasPhoto && !canAdd) return const SizedBox.shrink();
    if (_busy) {
      return const Padding(
        padding: EdgeInsets.all(12),
        child: SizedBox.square(
          dimension: 20,
          child: CircularProgressIndicator(strokeWidth: 2),
        ),
      );
    }
    return Wrap(
      children: [
        if (hasPhoto)
          TextButton.icon(
            onPressed: _view,
            icon: const Icon(AppIcons.gallery),
            label: Text(l10n.transferReceiptView),
          ),
        if (canRemove)
          TextButton.icon(
            onPressed: _remove,
            icon: const Icon(AppIcons.delete),
            label: Text(l10n.transferReceiptRemove),
          ),
        if (!hasPhoto && canAdd)
          TextButton.icon(
            onPressed: _attach,
            icon: const Icon(AppIcons.camera),
            label: Text(l10n.transferReceiptAdd),
          ),
      ],
    );
  }
}

/// The first page of the transfers the caller may see, of any status. Like the
/// other ledger lists, it starts over for another account or group.
final allTransfersProvider = FutureProvider.autoDispose<TransferPage?>((
  ref,
) async {
  ref.watch(authControllerProvider.select((auth) => auth.user?.id));
  final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
  if (groupId == null) return null;
  return ref
      .watch(ledgerApiProvider)
      .transfers(groupId, limit: ledgerPageSize);
});

/// Opens the list of transfers.
class TransfersLink extends StatelessWidget {
  const TransfersLink({required this.group, required this.people, super.key});

  final Group group;
  final List<Person> people;

  @override
  Widget build(BuildContext context) => OutlinedButton.icon(
    onPressed: () => Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (context) =>
            TransfersScreen(groupId: group.id, people: people),
      ),
    ),
    icon: const Icon(AppIcons.expenses),
    label: Text(AppLocalizations.of(context).transfersTitle),
  );
}

/// Payments, deposits, refunds and payouts, newest first, a page at a time.
class TransfersScreen extends ConsumerStatefulWidget {
  const TransfersScreen({
    required this.groupId,
    required this.people,
    super.key,
  });

  final String groupId;
  final List<Person> people;

  @override
  ConsumerState<TransfersScreen> createState() => _TransfersScreenState();
}

class _TransfersScreenState extends ConsumerState<TransfersScreen> {
  TransferPage? _base;
  List<Transfer> _more = [];

  /// Rows the server answered with after a change made here.
  final Map<String, Transfer> _changed = {};
  String? _cursor;
  bool _loadingMore = false;
  ApiException? _moreError;

  Future<void> _loadMore() async {
    final cursor = _cursor;
    final base = _base;
    if (cursor == null || _loadingMore) return;
    setState(() {
      _loadingMore = true;
      _moreError = null;
    });
    try {
      final page = await ref
          .read(ledgerApiProvider)
          .transfers(widget.groupId, limit: ledgerPageSize, cursor: cursor);
      // Dropped when the list started over in the meantime.
      if (!mounted || !identical(base, _base)) return;
      setState(() {
        _more = [..._more, ...page.transfers];
        // A page that adds nothing ends the list.
        _cursor = page.transfers.isEmpty || page.nextCursor == cursor
            ? null
            : page.nextCursor;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _moreError = e);
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    // The people and the id are those of the group it was opened for.
    final current = ref.watch(currentGroupProvider.select((g) => g?.id));
    final page = current == widget.groupId
        ? ref.watch(allTransfersProvider)
        : const AsyncData<TransferPage?>(null);
    Widget errorText(Object error) => Text(
      authErrorText(
        l10n,
        error is ApiException ? error : const ApiException(ApiErrorCode.unknown),
      ),
      style: AppTypography.bodyMd.copyWith(color: scheme.error),
    );
    // Amounts, names and notes, as protected as the list of expenses.
    return SecureScreen(
      child: Scaffold(
        appBar: AppBar(title: Text(l10n.transfersTitle)),
        body: SafeArea(
          child: page.when(
            loading: () => const Center(child: CircularProgressIndicator()),
            error: (error, _) => Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  errorText(error),
                  TextButton(
                    onPressed: () => ref.invalidate(allTransfersProvider),
                    child: Text(l10n.retryButton),
                  ),
                ],
              ),
            ),
            data: (data) {
              if (data == null) return Center(child: Text(l10n.ledgerNoGroup));
              if (!identical(data, _base)) {
                // A new first page: start over.
                _base = data;
                _more = [];
                _changed.clear();
                _cursor = data.nextCursor;
                _moreError = null;
              }
              final rows = [...data.transfers, ..._more];
              return RefreshIndicator(
                onRefresh: () async {
                  ref.invalidate(allTransfersProvider);
                  try {
                    await ref.read(allTransfersProvider.future);
                  } on Object {
                    // The screen shows the error.
                  }
                },
                child: ListView(
                  physics: const AlwaysScrollableScrollPhysics(),
                  padding: EdgeInsets.all(tokens.pageMargin),
                  children: [
                    if (rows.isEmpty)
                      Text(
                        l10n.transfersEmpty,
                        style: AppTypography.bodyMd.copyWith(
                          color: scheme.onSurfaceVariant,
                        ),
                      ),
                    for (final row in rows)
                      _TransferCard(
                        key: ValueKey(row.id),
                        groupId: widget.groupId,
                        names: LedgerNames(l10n, widget.people),
                        transfer: _changed[row.id] ?? row,
                        onChanged: (transfer) {
                          if (mounted) {
                            setState(() => _changed[transfer.id] = transfer);
                          }
                        },
                      ),
                    if (_moreError case final error?) errorText(error),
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
                ),
              );
            },
          ),
        ),
      ),
    );
  }
}

class _TransferCard extends StatelessWidget {
  const _TransferCard({
    required this.groupId,
    required this.names,
    required this.transfer,
    required this.onChanged,
    super.key,
  });

  final String groupId;
  final LedgerNames names;
  final Transfer transfer;
  final ValueChanged<Transfer> onChanged;

  @override
  Widget build(BuildContext context) {
    final l10n = names.l10n;
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Card(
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
            Text(
              '${ledgerStatusLabel(l10n, transfer.status)} · '
              '${formatDay(l10n, transfer.createdAt)}',
              style: AppTypography.bodySm.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
            if (transfer.note case final note?) Text(note),
            TransferReceiptButtons(
              groupId: groupId,
              transfer: transfer,
              onChanged: onChanged,
            ),
          ],
        ),
      ),
    );
  }
}
