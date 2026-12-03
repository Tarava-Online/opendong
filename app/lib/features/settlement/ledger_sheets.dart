import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../api/ledger_models.dart';
import '../../core/formatting.dart';
import '../../core/payment.dart';
import '../../expenses/money.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../expenses/receipt_widgets.dart';
import '../groups/group_services.dart';
import '../groups/group_widgets.dart';
import '../groups/permissions.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'settlement_format.dart';
import 'transfer_receipt.dart';

/// The longest note the contract accepts.
const int kLedgerNoteMax = 120;

/// No answer from the server: whether it recorded the request is unknown.
bool _outcomeUnknown(ApiException e) =>
    e.code == ApiErrorCode.network || e.code == ApiErrorCode.unknown;

/// A card number and an IBAN with copy buttons. Bank numbers are never logged
/// or kept: the window is secure while this is on screen (wrap in
/// [SecureScreen]).
class PayeeAccountBox extends ConsumerWidget {
  const PayeeAccountBox({required this.account, super.key});

  final PaymentAccount? account;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final account = this.account;
    final persian = l10n.localeName == 'fa';
    String shown(String value) => persian ? toPersianDigits(value) : value;

    Widget row(String label, String value, String copyValue) => Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                label,
                style: AppTypography.bodySm.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
              Directionality(
                textDirection: TextDirection.ltr,
                child: SelectableText(value, style: AppTypography.titleMd),
              ),
            ],
          ),
        ),
        IconButton(
          tooltip: l10n.ledgerCopy,
          icon: const Icon(AppIcons.copy),
          onPressed: () async {
            await ref.read(copyTextProvider)(copyValue);
            if (context.mounted) showMessage(context, l10n.ledgerCopied);
          },
        ),
      ],
    );

    return DecoratedBox(
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(tokens.radiusMd),
        border: Border.all(color: scheme.outlineVariant),
      ),
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceMd),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(l10n.payeeAccountTitle, style: AppTypography.labelLg),
            if (account == null || account.isEmpty)
              Padding(
                padding: EdgeInsets.only(top: tokens.spaceXs),
                child: Text(
                  l10n.payeeNone,
                  style: AppTypography.bodyMd.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
              ),
            if (account?.paymentCard case final card?)
              row(l10n.payeeCard, shown(groupByFour(card)), card),
            if (account?.iban case final iban?)
              row(l10n.payeeIban, shown(iban), iban),
          ],
        ),
      ),
    );
  }
}

/// Which sheet of money a [TransferSheet] is.
enum TransferSheetKind {
  /// The caller pays a member.
  pay,

  /// The caller records that a member paid them.
  receive,

  /// A member adds to their deposit.
  deposit,

  /// The custodian records a deposit a member handed over.
  depositReceived,

  /// The custodian gives a deposit back.
  refund,

  /// The custodian pays a member out of the fund.
  payout,
}

/// Records a transfer. The id is made once when the sheet opens and reused on
/// every retry, so a lost answer never records the money twice.
class TransferSheet extends ConsumerStatefulWidget {
  const TransferSheet({
    required this.groupId,
    required this.myPersonId,
    required this.sheetKind,
    required this.people,
    this.otherPersonId,
    this.initialAmount,
    this.account,
    super.key,
  });

  final String groupId;
  final String myPersonId;
  final TransferSheetKind sheetKind;
  final List<Person> people;

  /// The member on the other side; null where the user picks one.
  final String? otherPersonId;
  final int? initialAmount;

  /// Where the money goes, shown above the amount.
  final PaymentAccount? account;

  @override
  ConsumerState<TransferSheet> createState() => _TransferSheetState();
}

class _TransferSheetState extends ConsumerState<TransferSheet> {
  late final String _id = ref.read(newLedgerIdProvider)();
  late final TextEditingController _amount;
  final TextEditingController _note = TextEditingController();
  String? _other;
  bool _amountInvalid = false;
  bool _busy = false;

  /// No answer came: the first try may have been recorded, so a retry must be
  /// the very same request. The fields stay as they were.
  bool _locked = false;
  ApiException? _error;

  /// The optional receipt photo, uploaded after the transfer is recorded.
  Uint8List? _photo;
  bool _picking = false;
  bool _uploading = false;

  bool get _needsPick => widget.otherPersonId == null;

  bool _seeded = false;

  @override
  void initState() {
    super.initState();
    _other = widget.otherPersonId;
    _amount = TextEditingController();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final initial = widget.initialAmount;
    if (!_seeded && initial != null) {
      _amount.text = amountFieldText(
        initial,
        persian: AppLocalizations.of(context).localeName == 'fa',
      );
    }
    _seeded = true;
  }

  @override
  void dispose() {
    _amount.dispose();
    _note.dispose();
    super.dispose();
  }

  TransferKind get _kind => switch (widget.sheetKind) {
    TransferSheetKind.pay || TransferSheetKind.receive => TransferKind.payment,
    TransferSheetKind.deposit ||
    TransferSheetKind.depositReceived => TransferKind.deposit,
    TransferSheetKind.refund => TransferKind.refund,
    TransferSheetKind.payout => TransferKind.payout,
  };

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    final amount = parseAmount(_amount.text);
    final other = _other;
    if (amount == null || amount < kMinMoney || amount > kMaxMoney) {
      setState(() => _amountInvalid = true);
      return;
    }
    if (other == null) {
      setState(() => _error = const ApiException(ApiErrorCode.invalidParty));
      return;
    }
    final me = widget.myPersonId;
    final (String? from, String? to) = switch (widget.sheetKind) {
      TransferSheetKind.pay => (me, other),
      TransferSheetKind.receive => (other, me),
      TransferSheetKind.deposit => (me, null),
      TransferSheetKind.depositReceived => (other, null),
      TransferSheetKind.refund || TransferSheetKind.payout => (null, other),
    };
    final note = _note.text.trim();
    // The sheet can be swiped away while a request runs; what follows must
    // not need it.
    final api = ref.read(ledgerApiProvider);
    final container = ProviderScope.containerOf(context, listen: false);
    final messenger = ScaffoldMessenger.of(context);
    final photo = _photo;
    setState(() {
      _busy = true;
      _amountInvalid = false;
      _error = null;
    });
    try {
      final transfer = await api.createTransfer(
        widget.groupId,
        id: _id,
        kind: _kind,
        amount: amount,
        fromPersonId: from,
        toPersonId: to,
        note: note.isEmpty ? null : note,
      );
      var message = l10n.ledgerRecorded;
      // A replayed create may already have it.
      if (photo != null && transfer.receiptId == null) {
        if (mounted) setState(() => _uploading = true);
        try {
          await api.addTransferReceipt(widget.groupId, transfer.id, photo);
        } on ApiException {
          // The money is recorded either way, and an upload is never repeated
          // by itself: the answer may have been lost after it landed.
          message = l10n.transferReceiptNotAttached;
        }
      }
      refreshLedger(container.invalidate);
      if (messenger.mounted) {
        messenger
          ..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(content: Text(message)));
      }
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.idConflict) return _alreadyRecorded(e);
      setState(() {
        _busy = false;
        _error = e;
        _locked = _outcomeUnknown(e);
      });
    }
  }

  Future<void> _pickPhoto() async {
    if (_picking) return;
    setState(() => _picking = true);
    final bytes = await pickTransferReceipt(context, ref);
    if (!mounted) return;
    setState(() {
      _picking = false;
      if (bytes != null) _photo = bytes;
    });
  }

  String _title(AppLocalizations l10n) => switch (widget.sheetKind) {
    TransferSheetKind.pay => l10n.ledgerPaymentTitle,
    TransferSheetKind.receive => l10n.ledgerReceiptTitle,
    TransferSheetKind.deposit => l10n.ledgerDepositTitle,
    TransferSheetKind.depositReceived => l10n.ledgerDepositReceivedTitle,
    TransferSheetKind.refund => l10n.ledgerRefundTitle,
    TransferSheetKind.payout => l10n.ledgerPayoutTitle,
  };

  /// The id is made by this sheet alone, so "used, but not an exact replay"
  /// means an earlier try of this sheet did land.
  void _alreadyRecorded(ApiException e) {
    refreshLedger(ref.invalidate);
    if (_photo == null) {
      showApiError(context, e);
    } else {
      showMessage(
        context,
        AppLocalizations.of(context).transferReceiptNotAttached,
      );
    }
    Navigator.of(context).pop(true);
  }

  /// A sheet closed after a lost answer reloads: the entry may exist.
  void _onPop(bool didPop) {
    if (didPop && _locked && mounted) refreshLedger(ref.invalidate);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final names = LedgerNames(l10n, widget.people);
    // The custodian may also put their own money into the fund: the server
    // confirms such a deposit at once (ADR-0007, Transfers).
    final selfAllowed = widget.sheetKind == TransferSheetKind.depositReceived;
    final candidates = [
      for (final person in activeMembers(widget.people))
        if (selfAllowed || person.id != widget.myPersonId) person,
    ];
    final showAccount = widget.account != null ||
        widget.sheetKind == TransferSheetKind.pay ||
        widget.sheetKind == TransferSheetKind.deposit;
    return PopScope(
      canPop: !_uploading,
      onPopInvokedWithResult: (didPop, _) => _onPop(didPop),
      child: SecureScreen(
      child: Padding(
        padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
        child: SafeArea(
          child: SingleChildScrollView(
            padding: EdgeInsets.all(tokens.pageMargin),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(_title(l10n), style: AppTypography.headlineMd),
                SizedBox(height: tokens.spaceMd),
                if (!_needsPick)
                  Text(
                    names.name(widget.otherPersonId),
                    style: AppTypography.titleMd,
                  ),
                if (_needsPick)
                  DropdownButtonFormField<String>(
                    initialValue: _other,
                    decoration: InputDecoration(
                      labelText: l10n.ledgerPickMember,
                    ),
                    items: [
                      for (final person in candidates)
                        DropdownMenuItem(
                          value: person.id,
                          child: Text(
                            person.id == widget.myPersonId
                                ? '${personName(l10n, person)} (${l10n.youBadge})'
                                : personName(l10n, person),
                          ),
                        ),
                    ],
                    onChanged: _busy || _locked
                        ? null
                        : (id) => setState(() => _other = id),
                  ),
                if (showAccount) ...[
                  SizedBox(height: tokens.spaceMd),
                  PayeeAccountBox(account: widget.account),
                ],
                SizedBox(height: tokens.spaceMd),
                TextField(
                  controller: _amount,
                  enabled: !_busy && !_locked,
                  keyboardType: TextInputType.number,
                  inputFormatters: [
                    AmountInputFormatter(persian: l10n.localeName == 'fa'),
                  ],
                  decoration: InputDecoration(
                    labelText: l10n.ledgerAmountLabel,
                    errorText: _amountInvalid ? l10n.ledgerAmountInvalid : null,
                  ),
                ),
                SizedBox(height: tokens.spaceSm),
                TextField(
                  controller: _note,
                  enabled: !_busy && !_locked,
                  maxLength: kLedgerNoteMax,
                  inputFormatters: [
                    LengthLimitingTextInputFormatter(kLedgerNoteMax),
                  ],
                  decoration: InputDecoration(labelText: l10n.ledgerNoteLabel),
                ),
                if (_photo case final photo?)
                  Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: ReceiptThumb.memory(
                      bytes: photo,
                      label: l10n.receiptTitle,
                      onRemove: _busy
                          ? null
                          : () => setState(() => _photo = null),
                    ),
                  )
                else
                  Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: TextButton.icon(
                      onPressed: _busy || _picking ? null : _pickPhoto,
                      icon: const Icon(AppIcons.camera),
                      label: Text(l10n.transferReceiptAdd),
                    ),
                  ),
                Padding(
                  padding: EdgeInsets.only(
                    top: tokens.spaceXs,
                    bottom: tokens.spaceSm,
                  ),
                  child: Text(
                    l10n.transferReceiptHint,
                    style: AppTypography.bodySm.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                ),
                if (_error case final error?)
                  Padding(
                    padding: EdgeInsets.only(bottom: tokens.spaceSm),
                    child: Text(
                      authErrorText(l10n, error),
                      style: AppTypography.bodyMd.copyWith(color: scheme.error),
                    ),
                  ),
                if (_locked)
                  Padding(
                    padding: EdgeInsets.only(bottom: tokens.spaceSm),
                    child: Text(l10n.ledgerRetryLocked),
                  ),
                FilledButton(
                  onPressed: _busy || _picking ? null : _submit,
                  child: _busy
                      ? const SizedBox.square(
                          dimension: 20,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : Text(l10n.ledgerSubmit),
                ),
              ],
            ),
          ),
        ),
      ),
      ),
    );
  }
}

/// Records a personal debt: the caller owes, or is owed by, another member.
class DebtSheet extends ConsumerStatefulWidget {
  const DebtSheet({
    required this.groupId,
    required this.myPersonId,
    required this.people,
    super.key,
  });

  final String groupId;
  final String myPersonId;
  final List<Person> people;

  @override
  ConsumerState<DebtSheet> createState() => _DebtSheetState();
}

class _DebtSheetState extends ConsumerState<DebtSheet> {
  late final String _id = ref.read(newLedgerIdProvider)();
  final TextEditingController _amount = TextEditingController();
  final TextEditingController _note = TextEditingController();
  bool _iOwe = true;
  String? _other;
  bool _amountInvalid = false;
  bool _busy = false;

  /// No answer came: the first try may have been recorded, so a retry must be
  /// the very same request. The fields stay as they were.
  bool _locked = false;
  ApiException? _error;

  @override
  void dispose() {
    _amount.dispose();
    _note.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    final amount = parseAmount(_amount.text);
    final other = _other;
    if (amount == null || amount < kMinMoney || amount > kMaxMoney) {
      setState(() => _amountInvalid = true);
      return;
    }
    if (other == null) {
      setState(() => _error = const ApiException(ApiErrorCode.invalidParty));
      return;
    }
    final me = widget.myPersonId;
    final note = _note.text.trim();
    setState(() {
      _busy = true;
      _amountInvalid = false;
      _error = null;
    });
    try {
      await ref
          .read(ledgerApiProvider)
          .createDebt(
            widget.groupId,
            id: _id,
            debtorPersonId: _iOwe ? me : other,
            creditorPersonId: _iOwe ? other : me,
            amount: amount,
            note: note.isEmpty ? null : note,
          );
      refreshLedger(ref.invalidate);
      if (!mounted) return;
      showMessage(context, l10n.ledgerRecorded);
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.idConflict) return _alreadyRecorded(e);
      setState(() {
        _busy = false;
        _error = e;
        _locked = _outcomeUnknown(e);
      });
    }
  }

  /// The id is made by this sheet alone, so "used, but not an exact replay"
  /// means an earlier try of this sheet did land.
  void _alreadyRecorded(ApiException e) {
    refreshLedger(ref.invalidate);
    showApiError(context, e);
    Navigator.of(context).pop(true);
  }

  /// A sheet closed after a lost answer reloads: the entry may exist.
  void _onPop(bool didPop) {
    if (didPop && _locked && mounted) refreshLedger(ref.invalidate);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final candidates = [
      for (final person in activeMembers(widget.people))
        if (person.id != widget.myPersonId) person,
    ];
    return PopScope(
      onPopInvokedWithResult: (didPop, _) => _onPop(didPop),
      child: Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SafeArea(
        child: SingleChildScrollView(
          padding: EdgeInsets.all(tokens.pageMargin),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(l10n.debtAdd, style: AppTypography.headlineMd),
              SizedBox(height: tokens.spaceMd),
              SegmentedButton<bool>(
                showSelectedIcon: false,
                segments: [
                  ButtonSegment(value: true, label: Text(l10n.debtIOwe)),
                  ButtonSegment(value: false, label: Text(l10n.debtOwedToMe)),
                ],
                selected: {_iOwe},
                onSelectionChanged: _busy || _locked
                    ? null
                    : (value) => setState(() => _iOwe = value.first),
              ),
              SizedBox(height: tokens.spaceMd),
              DropdownButtonFormField<String>(
                initialValue: _other,
                decoration: InputDecoration(labelText: l10n.debtOtherPerson),
                items: [
                  for (final person in candidates)
                    DropdownMenuItem(
                      value: person.id,
                      child: Text(personName(l10n, person)),
                    ),
                ],
                onChanged: _busy || _locked
                        ? null
                        : (id) => setState(() => _other = id),
              ),
              SizedBox(height: tokens.spaceMd),
              TextField(
                controller: _amount,
                enabled: !_busy && !_locked,
                keyboardType: TextInputType.number,
                inputFormatters: [
                  AmountInputFormatter(persian: l10n.localeName == 'fa'),
                ],
                decoration: InputDecoration(
                  labelText: l10n.ledgerAmountLabel,
                  errorText: _amountInvalid ? l10n.ledgerAmountInvalid : null,
                ),
              ),
              SizedBox(height: tokens.spaceSm),
              TextField(
                controller: _note,
                enabled: !_busy && !_locked,
                maxLength: kLedgerNoteMax,
                inputFormatters: [
                  LengthLimitingTextInputFormatter(kLedgerNoteMax),
                ],
                decoration: InputDecoration(labelText: l10n.ledgerNoteLabel),
              ),
              if (_error case final error?)
                Padding(
                  padding: EdgeInsets.only(bottom: tokens.spaceSm),
                  child: Text(
                    authErrorText(l10n, error),
                    style: AppTypography.bodyMd.copyWith(color: scheme.error),
                  ),
                ),
              if (_locked)
                Padding(
                  padding: EdgeInsets.only(bottom: tokens.spaceSm),
                  child: Text(l10n.ledgerRetryLocked),
                ),
              FilledButton(
                onPressed: _busy ? null : _submit,
                child: _busy
                    ? const SizedBox.square(
                        dimension: 20,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : Text(l10n.ledgerSubmit),
              ),
            ],
          ),
        ),
      ),
      ),
    );
  }
}

/// Asks an admin whom to offer the custodian role to; the member's id, or null.
Future<String?> pickCustodianCandidate(
  BuildContext context,
  List<Person> people, {
  required String? currentCustodianId,
}) {
  final l10n = AppLocalizations.of(context);
  return showDialog<String>(
    context: context,
    builder: (context) => SimpleDialog(
      title: Text(l10n.fundOfferPick),
      children: [
        for (final person in activeMembers(people))
          if (person.id != currentCustodianId)
            SimpleDialogOption(
              onPressed: () => Navigator.of(context).pop(person.id),
              child: Text(personName(l10n, person)),
            ),
      ],
    ),
  );
}
