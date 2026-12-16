/// Wire models of the `ledger` tag of `contract/openapi.yaml` (ADR-0007).
///
/// They hold balances, names and bank card / IBAN numbers: no `toString` on
/// purpose, and nothing of them is ever written to disk or logs. Money is
/// `int` (toman, signed where the contract says so): a fraction in an answer
/// makes the cast fail instead of being rounded.
library;

import 'event_models.dart' show GuestMode;

DateTime _instant(Object? value) => DateTime.parse(value! as String);

DateTime? _instantOrNull(Object? value) =>
    value == null ? null : _instant(value);

Map<String, Object?> _map(Object? value) =>
    Map<String, Object?>.from(value! as Map);

List<T> _objects<T>(Object? value, T Function(Map<String, Object?>) parse) => [
  for (final item in value! as List) parse(_map(item)),
];

T _byName<T extends Enum>(List<T> values, Object? value, String what) =>
    values.firstWhere(
      (v) => v.name == value,
      orElse: () => throw FormatException('unknown $what'),
    );

/// `LedgerStatus`. An accepted debt and a confirmed transfer are `confirmed`.
enum LedgerStatus {
  pending,
  confirmed,
  rejected,
  cancelled;

  static LedgerStatus fromWire(Object? value) =>
      _byName(values, value, 'ledger status');
}

/// `TransferKind`.
enum TransferKind {
  payment,
  deposit,
  refund,
  payout;

  static TransferKind fromWire(Object? value) =>
      _byName(values, value, 'transfer kind');
}

/// `PaymentAccount`: where to send money. Either number may be missing.
class PaymentAccount {
  const PaymentAccount({this.paymentCard, this.iban});

  factory PaymentAccount.fromJson(Map<String, Object?> json) => PaymentAccount(
    paymentCard: json['payment_card'] as String?,
    iban: json['iban'] as String?,
  );

  final String? paymentCard;
  final String? iban;

  bool get isEmpty => paymentCard == null && iban == null;
}

/// `MyBalance` (ledgerMine).
class MyBalance {
  const MyBalance({
    required this.balance,
    required this.deposit,
    required this.waitingForMe,
  });

  factory MyBalance.fromJson(Map<String, Object?> json) => MyBalance(
    balance: json['balance']! as int,
    deposit: json['deposit']! as int,
    waitingForMe: json['waiting_for_me']! as int,
  );

  /// Signed toman: positive means the group owes the caller.
  final int balance;
  final int deposit;

  /// Pending transfers and debts the caller must confirm.
  final int waitingForMe;
}

/// `MyLedgerLine.kind`.
enum LedgerLineKind {
  event,
  eventReversal('event_reversal'),
  cover,
  coverReversal('cover_reversal'),
  deposit,
  refund,
  payout,
  payment,
  debt;

  const LedgerLineKind([this._wire]);

  final String? _wire;

  String get wire => _wire ?? name;

  static LedgerLineKind fromWire(Object? value) => values.firstWhere(
    (v) => v.wire == value,
    orElse: () => throw const FormatException('unknown ledger line kind'),
  );
}

/// `MyLedgerLine.account`.
enum LedgerAccount {
  member,
  deposit;

  static LedgerAccount fromWire(Object? value) =>
      _byName(values, value, 'ledger account');
}

/// `MyLedgerLine.component`: which part of an event the line belongs to.
enum LedgerComponent {
  paid,
  charged,
  guestHeld('guest_held');

  const LedgerComponent([this._wire]);

  final String? _wire;

  String get wire => _wire ?? name;

  static LedgerComponent? fromWire(Object? value) {
    if (value == null) return null;
    return values.firstWhere(
      (v) => v.wire == value,
      orElse: () => throw const FormatException('unknown ledger component'),
    );
  }
}

/// The event a ledger line refers to.
class LedgerEventRef {
  const LedgerEventRef({required this.id, required this.name});

  factory LedgerEventRef.fromJson(Map<String, Object?> json) => LedgerEventRef(
    id: json['id']! as String,
    name: json['name']! as String,
  );

  final String id;
  final String name;
}

/// `MyLedgerLine.parties`: payer and receiver; for a debt the debtor
/// ([fromPersonId]) and the creditor. A null id is the fund.
class LedgerParties {
  const LedgerParties({required this.fromPersonId, required this.toPersonId});

  factory LedgerParties.fromJson(Map<String, Object?> json) => LedgerParties(
    fromPersonId: json['from_person_id'] as String?,
    toPersonId: json['to_person_id'] as String?,
  );

  final String? fromPersonId;
  final String? toPersonId;
}

/// `MyLedgerLine` (ledgerMyEntries).
class MyLedgerLine {
  const MyLedgerLine({
    required this.id,
    required this.kind,
    required this.account,
    required this.component,
    required this.amount,
    required this.event,
    required this.transferId,
    required this.debtId,
    required this.parties,
    required this.createdAt,
  });

  factory MyLedgerLine.fromJson(Map<String, Object?> json) => MyLedgerLine(
    id: json['id']! as String,
    kind: LedgerLineKind.fromWire(json['kind']),
    account: LedgerAccount.fromWire(json['account']),
    component: LedgerComponent.fromWire(json['component']),
    amount: json['amount']! as int,
    event: json['event'] == null
        ? null
        : LedgerEventRef.fromJson(_map(json['event'])),
    transferId: json['transfer_id'] as String?,
    debtId: json['debt_id'] as String?,
    parties: json['parties'] == null
        ? null
        : LedgerParties.fromJson(_map(json['parties'])),
    createdAt: _instant(json['created_at']),
  );

  final String id;
  final LedgerLineKind kind;
  final LedgerAccount account;
  final LedgerComponent? component;

  /// Signed: the change of the balance (`member`) or the deposit (`deposit`).
  final int amount;

  /// Null when the line has no event or the caller may no longer see it.
  final LedgerEventRef? event;
  final String? transferId;
  final String? debtId;

  /// Who paid and who received; null for a line without a counterpart.
  final LedgerParties? parties;
  final DateTime createdAt;
}

/// One page of [MyLedgerLine]s; [nextCursor] is the `Next-Cursor` header.
class LedgerLinePage {
  const LedgerLinePage(this.lines, {this.nextCursor});

  final List<MyLedgerLine> lines;
  final String? nextCursor;
}

/// `Party.kind`.
enum PartyKind {
  member,
  fund;

  static PartyKind fromWire(Object? value) => _byName(values, value, 'party');
}

/// `Party`: a member, or the fund (then [personId] is the custodian).
class Party {
  const Party({required this.kind, required this.personId});

  factory Party.fromJson(Map<String, Object?> json) => Party(
    kind: PartyKind.fromWire(json['kind']),
    personId: json['person_id'] as String?,
  );

  final PartyKind kind;
  final String? personId;
}

/// `SettlementTransfer`: one suggested payment.
class SettlementTransfer {
  const SettlementTransfer({
    required this.from,
    required this.to,
    required this.amount,
    required this.payeeAccount,
    this.household = false,
  });

  factory SettlementTransfer.fromJson(Map<String, Object?> json) =>
      SettlementTransfer(
        from: Party.fromJson(_map(json['from'])),
        to: Party.fromJson(_map(json['to'])),
        amount: json['amount']! as int,
        payeeAccount: json['payee_account'] == null
            ? null
            : PaymentAccount.fromJson(_map(json['payee_account'])),
        // Not sent by a server before 0.11.3.
        household: json['household'] == true,
      );

  final Party from;
  final Party to;
  final int amount;

  /// Set only on a transfer the caller pays to a member (and for the
  /// custodian on a fund payment to a member).
  final PaymentAccount? payeeAccount;

  /// Both sides have the same bearer, so no money may need to move.
  final bool household;
}

/// `MySettlement` (settlementMine).
class MySettlement {
  const MySettlement({
    required this.balance,
    required this.deposit,
    required this.transfers,
  });

  factory MySettlement.fromJson(Map<String, Object?> json) => MySettlement(
    balance: json['balance']! as int,
    deposit: json['deposit']! as int,
    transfers: _objects(json['transfers'], SettlementTransfer.fromJson),
  );

  /// The confirmed balance; [transfers] also count pending items.
  final int balance;
  final int deposit;
  final List<SettlementTransfer> transfers;
}

/// One member's deposit in a [FundOverview].
class FundDeposit {
  const FundDeposit({required this.personId, required this.deposit});

  factory FundDeposit.fromJson(Map<String, Object?> json) => FundDeposit(
    personId: json['person_id']! as String,
    deposit: json['deposit']! as int,
  );

  final String personId;
  final int deposit;
}

/// `FundOverview`: only the current custodian gets it.
class FundOverview {
  const FundOverview({
    required this.cash,
    required this.freeCash,
    required this.deposits,
  });

  factory FundOverview.fromJson(Map<String, Object?> json) => FundOverview(
    cash: json['cash']! as int,
    freeCash: json['free_cash']! as int,
    deposits: _objects(json['deposits'], FundDeposit.fromJson),
  );

  final int cash;
  final int freeCash;
  final List<FundDeposit> deposits;
}

/// `Fund` (fundGet and the custodian offer calls).
class Fund {
  const Fund({
    required this.custodianPersonId,
    required this.custodianAccount,
    required this.myDeposit,
    required this.offeredPersonId,
    required this.overview,
  });

  factory Fund.fromJson(Map<String, Object?> json) => Fund(
    custodianPersonId: json['custodian_person_id'] as String?,
    custodianAccount: json['custodian_account'] == null
        ? null
        : PaymentAccount.fromJson(_map(json['custodian_account'])),
    myDeposit: json['my_deposit']! as int,
    offeredPersonId: json['offered_person_id'] as String?,
    overview: json['overview'] == null
        ? null
        : FundOverview.fromJson(_map(json['overview'])),
  );

  /// Null while the group has no custodian: deposits are refused then.
  final String? custodianPersonId;

  /// Where a depositor sends money.
  final PaymentAccount? custodianAccount;
  final int myDeposit;

  /// The member the custodian role is offered to, if any.
  final String? offeredPersonId;

  /// Null unless the caller is the current custodian.
  final FundOverview? overview;
}

/// `Transfer`.
class Transfer {
  const Transfer({
    required this.id,
    required this.kind,
    required this.fromPersonId,
    required this.toPersonId,
    required this.custodianPersonId,
    required this.amount,
    required this.note,
    required this.status,
    required this.createdByPersonId,
    required this.createdAt,
    required this.decidedAt,
    required this.canConfirm,
    required this.canCancel,
    this.receiptId,
    this.canAddReceipt = false,
    this.canRemoveReceipt = false,
  });

  factory Transfer.fromJson(Map<String, Object?> json) => Transfer(
    id: json['id']! as String,
    kind: TransferKind.fromWire(json['kind']),
    fromPersonId: json['from_person_id'] as String?,
    toPersonId: json['to_person_id'] as String?,
    custodianPersonId: json['custodian_person_id'] as String?,
    amount: json['amount']! as int,
    note: json['note'] as String?,
    status: LedgerStatus.fromWire(json['status']),
    createdByPersonId: json['created_by_person_id']! as String,
    createdAt: _instant(json['created_at']),
    decidedAt: _instantOrNull(json['decided_at']),
    canConfirm: json['can_confirm']! as bool,
    canCancel: json['can_cancel']! as bool,
    // Absent on a server from before transfer receipts (migration 0015).
    receiptId: json['receipt_id'] as String?,
    canAddReceipt: json['can_add_receipt'] as bool? ?? false,
    canRemoveReceipt: json['can_remove_receipt'] as bool? ?? false,
  );

  final String id;
  final TransferKind kind;

  /// Null on the fund side of a refund or payout, and on a deposit's receiver.
  final String? fromPersonId;
  final String? toPersonId;
  final String? custodianPersonId;
  final int amount;
  final String? note;
  final LedgerStatus status;
  final String createdByPersonId;
  final DateTime createdAt;
  final DateTime? decidedAt;

  /// The caller may confirm or reject it now.
  final bool canConfirm;
  final bool canCancel;

  /// Its receipt photo, if it has one the caller may see.
  final String? receiptId;
  final bool canAddReceipt;
  final bool canRemoveReceipt;
}

/// `TransferReceipt`: the photo of a transfer behind a short-lived URL.
class TransferReceipt {
  const TransferReceipt({required this.id, required this.url});

  factory TransferReceipt.fromJson(Map<String, Object?> json) =>
      TransferReceipt(id: json['id']! as String, url: json['url']! as String);

  final String id;
  final String url;
}

/// One page of [Transfer]s.
class TransferPage {
  const TransferPage(this.transfers, {this.nextCursor});

  final List<Transfer> transfers;
  final String? nextCursor;
}

/// `Debt`: a personal debt between two members, outside events.
class Debt {
  const Debt({
    required this.id,
    required this.debtorPersonId,
    required this.creditorPersonId,
    required this.amount,
    required this.note,
    required this.status,
    required this.createdByPersonId,
    required this.createdAt,
    required this.decidedAt,
    required this.canAccept,
    required this.canCancel,
  });

  factory Debt.fromJson(Map<String, Object?> json) => Debt(
    id: json['id']! as String,
    debtorPersonId: json['debtor_person_id']! as String,
    creditorPersonId: json['creditor_person_id']! as String,
    amount: json['amount']! as int,
    note: json['note'] as String?,
    status: LedgerStatus.fromWire(json['status']),
    createdByPersonId: json['created_by_person_id']! as String,
    createdAt: _instant(json['created_at']),
    decidedAt: _instantOrNull(json['decided_at']),
    canAccept: json['can_accept']! as bool,
    canCancel: json['can_cancel']! as bool,
  );

  final String id;
  final String debtorPersonId;
  final String creditorPersonId;
  final int amount;
  final String? note;
  final LedgerStatus status;
  final String createdByPersonId;
  final DateTime createdAt;
  final DateTime? decidedAt;

  /// The caller may accept or reject it now.
  final bool canAccept;
  final bool canCancel;
}

/// One page of [Debt]s.
class DebtPage {
  const DebtPage(this.debts, {this.nextCursor});

  final List<Debt> debts;
  final String? nextCursor;
}

/// `DongParticipant.kind`.
enum DongParticipantKind {
  attendee,
  guest;

  static DongParticipantKind fromWire(Object? value) =>
      _byName(values, value, 'dong participant');
}

/// `DongParticipant`: one attendee or guest and the final share.
class DongParticipant {
  const DongParticipant({
    required this.kind,
    required this.id,
    required this.weightPermille,
    required this.bearerPersonId,
    required this.guestMode,
    required this.share,
  });

  factory DongParticipant.fromJson(Map<String, Object?> json) =>
      DongParticipant(
        kind: DongParticipantKind.fromWire(json['kind']),
        id: json['id']! as String,
        weightPermille: json['weight_permille']! as int,
        bearerPersonId: json['bearer_person_id'] as String?,
        guestMode: json['guest_mode'] == null
            ? null
            : GuestMode.fromWire(json['guest_mode']),
        share: json['share']! as int,
      );

  final DongParticipantKind kind;

  /// A person id (attendee) or a guest id. Names come from the event.
  final String id;
  final int weightPermille;

  /// Who pays the share; null for a `self` or `shared` guest.
  final String? bearerPersonId;
  final GuestMode? guestMode;

  /// 0 for a `shared` guest, whose part is spread over the attendees.
  final int share;
}

/// `DongBearer`: what one payer paid and is charged for the event.
class DongBearer {
  const DongBearer({
    required this.personId,
    required this.paid,
    required this.charged,
    required this.guestHeld,
    required this.net,
  });

  factory DongBearer.fromJson(Map<String, Object?> json) => DongBearer(
    personId: json['person_id']! as String,
    paid: json['paid']! as int,
    charged: json['charged']! as int,
    guestHeld: json['guest_held']! as int,
    net: json['net']! as int,
  );

  final String personId;
  final int paid;
  final int charged;
  final int guestHeld;

  /// `paid - charged`; positive means the person is owed for this event.
  final int net;
}

/// `GuestDue`: money a guest owes a member (self-paying guests).
class GuestDue {
  const GuestDue({
    required this.id,
    required this.guestId,
    required this.creditorPersonId,
    required this.amount,
    required this.receivedAt,
    required this.canMark,
  });

  factory GuestDue.fromJson(Map<String, Object?> json) => GuestDue(
    id: json['id'] as String?,
    guestId: json['guest_id']! as String,
    creditorPersonId: json['creditor_person_id']! as String,
    amount: json['amount']! as int,
    receivedAt: _instantOrNull(json['received_at']),
    canMark: json['can_mark']! as bool,
  );

  /// Null in a preview.
  final String? id;
  final String guestId;
  final String creditorPersonId;
  final int amount;
  final DateTime? receivedAt;
  final bool canMark;
}

/// `EventDong` (eventDong).
class EventDong {
  const EventDong({
    required this.preview,
    required this.total,
    required this.participants,
    required this.bearers,
    required this.guestDues,
  });

  factory EventDong.fromJson(Map<String, Object?> json) => EventDong(
    preview: json['preview']! as bool,
    total: json['total']! as int,
    participants: _objects(json['participants'], DongParticipant.fromJson),
    bearers: _objects(json['bearers'], DongBearer.fromJson),
    guestDues: _objects(json['guest_dues'], GuestDue.fromJson),
  );

  /// True for a scheduled event: computed from the live data, not final.
  final bool preview;
  final int total;
  final List<DongParticipant> participants;
  final List<DongBearer> bearers;
  final List<GuestDue> guestDues;
}
