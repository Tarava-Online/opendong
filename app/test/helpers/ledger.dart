/// Contract-shaped JSON of the `ledger` tag, for tests.
library;

import 'package:dio/dio.dart';

import 'fakes.dart';
import 'groups.dart';

Map<String, Object?> myBalanceJson({
  int balance = -150000,
  int deposit = 2450000,
  int waiting = 1,
}) => {'balance': balance, 'deposit': deposit, 'waiting_for_me': waiting};

Map<String, Object?> ledgerLineJson({
  String id = 'l1',
  String kind = 'event',
  String account = 'member',
  String? component = 'charged',
  int amount = -250000,
  Map<String, Object?>? event = const {'id': 'e1', 'name': 'کوه'},
  String? transferId,
  String? debtId,
  Map<String, Object?>? parties,
}) => {
  'id': id,
  'kind': kind,
  'account': account,
  'component': component,
  'amount': amount,
  'event': event,
  'transfer_id': transferId,
  'debt_id': debtId,
  'parties': parties,
  'created_at': '2026-11-30T09:15:00Z',
};

Map<String, Object?> paymentAccountJson({
  String? card = '6037991234567890',
  String? iban = 'IR120170000000123456789012',
}) => {'payment_card': card, 'iban': iban};

Map<String, Object?> partyJson(String kind, String? personId) => {
  'kind': kind,
  'person_id': personId,
};

Map<String, Object?> settlementTransferJson({
  Map<String, Object?>? from,
  Map<String, Object?>? to,
  int amount = 340000,
  Map<String, Object?>? payee,
  bool household = false,
}) => {
  'from': from ?? partyJson('member', 'p1'),
  'to': to ?? partyJson('member', 'p2'),
  'amount': amount,
  'household': household,
  'payee_account': payee,
};

Map<String, Object?> mySettlementJson({
  int balance = -340000,
  int deposit = 0,
  List<Map<String, Object?>>? transfers,
}) => {
  'balance': balance,
  'deposit': deposit,
  'transfers': transfers ?? [settlementTransferJson(payee: paymentAccountJson())],
};

Map<String, Object?> fundJson({
  String? custodian = 'p2',
  Map<String, Object?>? account,
  int myDeposit = 100000,
  String? offered,
  Map<String, Object?>? overview,
}) => {
  'custodian_person_id': custodian,
  'custodian_account': account,
  'my_deposit': myDeposit,
  'offered_person_id': offered,
  'overview': overview,
};

Map<String, Object?> fundOverviewJson() => {
  'cash': 900000,
  'free_cash': 400000,
  'deposits': [
    {'person_id': 'p1', 'deposit': 100000},
    {'person_id': 'p3', 'deposit': 400000},
  ],
};

Map<String, Object?> transferJson({
  String id = 't1',
  String kind = 'payment',
  String? from = 'p1',
  String? to = 'p2',
  String? custodian,
  int amount = 340000,
  String? note,
  String status = 'pending',
  String createdBy = 'p1',
  String? decidedAt,
  bool canConfirm = false,
  bool canCancel = true,
  String? receiptId,
  bool canAddReceipt = false,
  bool canRemoveReceipt = false,
}) => {
  'id': id,
  'kind': kind,
  'from_person_id': from,
  'to_person_id': to,
  'custodian_person_id': custodian,
  'amount': amount,
  'note': note,
  'status': status,
  'created_by_person_id': createdBy,
  'created_at': '2026-11-30T10:00:00Z',
  'decided_at': decidedAt,
  'can_confirm': canConfirm,
  'can_cancel': canCancel,
  'receipt_id': receiptId,
  'can_add_receipt': canAddReceipt,
  'can_remove_receipt': canRemoveReceipt,
};

Map<String, Object?> debtJson({
  String id = 'd1',
  String debtor = 'p2',
  String creditor = 'p1',
  int amount = 500000,
  String? note,
  String status = 'pending',
  String createdBy = 'p1',
  bool canAccept = false,
  bool canCancel = true,
}) => {
  'id': id,
  'debtor_person_id': debtor,
  'creditor_person_id': creditor,
  'amount': amount,
  'note': note,
  'status': status,
  'created_by_person_id': createdBy,
  'created_at': '2026-11-18T10:00:00Z',
  'decided_at': null,
  'can_accept': canAccept,
  'can_cancel': canCancel,
};

Map<String, Object?> guestDueJson({
  String? id = 'due1',
  String? receivedAt,
  bool canMark = true,
}) => {
  'id': id,
  'guest_id': 'gu1',
  'creditor_person_id': 'p1',
  'amount': 120000,
  'received_at': receivedAt,
  'can_mark': canMark,
};

Map<String, Object?> eventDongJson({bool preview = false}) => {
  'preview': preview,
  'total': 1000000,
  'participants': [
    {
      'kind': 'attendee',
      'id': 'p1',
      'weight_permille': 1000,
      'bearer_person_id': 'p1',
      'guest_mode': null,
      'share': 600000,
    },
    {
      'kind': 'guest',
      'id': 'gu1',
      'weight_permille': 500,
      'bearer_person_id': null,
      'guest_mode': 'self',
      'share': 400000,
    },
  ],
  'bearers': [
    {'person_id': 'p1', 'paid': 1000000, 'charged': 600000, 'guest_held': 400000, 'net': 400000},
  ],
  'guest_dues': [guestDueJson()],
};

/// A group with nothing recorded: every ledger read answers empty.
ResponseBody emptyLedger(RecordedRequest r) {
  final path = r.path;
  if (path.endsWith('/people')) return jsonBody(200, twoHouseholds());
  if (path.endsWith('/ledger/me')) {
    return jsonBody(200, myBalanceJson(balance: 0, deposit: 0, waiting: 0));
  }
  if (path.endsWith('/settlement')) {
    return jsonBody(200, mySettlementJson(balance: 0, transfers: []));
  }
  if (path.endsWith('/fund')) return jsonBody(200, fundJson(custodian: null, myDeposit: 0));
  if (path.endsWith('/transfers') || path.endsWith('/debts') || path.endsWith('/entries')) {
    return jsonBody(200, <Object?>[]);
  }
  return errorBody(500, 'unexpected ${r.method} $path');
}
