import '../../api/group_models.dart';
import '../../api/ledger_models.dart';
import '../../l10n/gen/app_localizations.dart';
import '../groups/group_widgets.dart';

/// Turns the ids of ledger answers into names. A person who is gone, or an id
/// the caller cannot see, is «عضو حذف‌شده».
class LedgerNames {
  LedgerNames(this.l10n, List<Person> people)
    : _people = {for (final person in people) person.id: person};

  final AppLocalizations l10n;
  final Map<String, Person> _people;

  Person? person(String? id) => id == null ? null : _people[id];

  String name(String? id) {
    final found = person(id);
    return found == null ? l10n.deletedMember : personName(l10n, found);
  }

  String party(Party party) =>
      party.kind == PartyKind.fund ? l10n.settlementFund : name(party.personId);
}

String ledgerStatusLabel(AppLocalizations l10n, LedgerStatus status) =>
    switch (status) {
      LedgerStatus.pending => l10n.ledgerStatusPending,
      LedgerStatus.confirmed => l10n.ledgerStatusConfirmed,
      LedgerStatus.rejected => l10n.ledgerStatusRejected,
      LedgerStatus.cancelled => l10n.ledgerStatusCancelled,
    };

String transferKindLabel(AppLocalizations l10n, TransferKind kind) =>
    switch (kind) {
      TransferKind.payment => l10n.transferKindPayment,
      TransferKind.deposit => l10n.transferKindDeposit,
      TransferKind.refund => l10n.transferKindRefund,
      TransferKind.payout => l10n.transferKindPayout,
    };

/// «from ← to»; the fund side is the fund.
String transferParties(LedgerNames names, Transfer transfer) {
  final l10n = names.l10n;
  final from = transfer.fromPersonId == null
      ? l10n.settlementFund
      : names.name(transfer.fromPersonId);
  final to = transfer.toPersonId == null
      ? l10n.settlementFund
      : names.name(transfer.toPersonId);
  return l10n.settlementMemberToMember(from, to);
}

String lineKindLabel(AppLocalizations l10n, LedgerLineKind kind) =>
    switch (kind) {
      LedgerLineKind.event => l10n.lineKindEvent,
      LedgerLineKind.eventReversal => l10n.lineKindEventReversal,
      LedgerLineKind.cover => l10n.lineKindCover,
      LedgerLineKind.coverReversal => l10n.lineKindCoverReversal,
      LedgerLineKind.deposit => l10n.lineKindDeposit,
      LedgerLineKind.refund => l10n.lineKindRefund,
      LedgerLineKind.payout => l10n.lineKindPayout,
      LedgerLineKind.payment => l10n.lineKindPayment,
      LedgerLineKind.debt => l10n.lineKindDebt,
    };

/// «پرداخت · کوه»: the kind and, when the caller may see it, the event.
String lineTitle(AppLocalizations l10n, MyLedgerLine line) {
  final kind = lineKindLabel(l10n, line.kind);
  final event = line.event;
  return event == null ? kind : l10n.lineWithEvent(kind, event.name);
}

/// Who paid and who received; for a debt, who owes whom. Null for a line without
/// a counterpart.
String? lineParties(LedgerNames names, MyLedgerLine line) {
  final parties = line.parties;
  if (parties == null) return null;
  final l10n = names.l10n;
  String side(String? id) => id == null ? l10n.settlementFund : names.name(id);
  final from = side(parties.fromPersonId);
  final to = side(parties.toPersonId);
  return line.kind == LedgerLineKind.debt
      ? l10n.lineDebtParties(from, to)
      : l10n.settlementMemberToMember(from, to);
}
