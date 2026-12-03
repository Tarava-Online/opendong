import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/event_models.dart';
import 'package:dongino/api/ledger_api.dart';
import 'package:dongino/api/ledger_models.dart';
import 'package:dongino/features/auth/auth_error_text.dart';
import 'package:dongino/l10n/gen/app_localizations_en.dart';
import 'package:dongino/l10n/gen/app_localizations_fa.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/ledger.dart';

(LedgerApi, FakeAdapter) _api(FakeHandler handler) {
  final adapter = FakeAdapter(handler);
  return (LedgerApi(fakeDio(adapter)), adapter);
}

const _g = '/v1/groups/g1';

Matcher _apiError(ApiErrorCode code) =>
    isA<ApiException>().having((e) => e.code, 'code', code);

ResponseBody _pdfBody(int status, List<int> bytes) => ResponseBody.fromBytes(
  bytes,
  status,
  headers: {
    Headers.contentTypeHeader: ['application/pdf'],
  },
);

void main() {
  group('statements', () {
    final pdf = Uint8List.fromList([0x25, 0x50, 0x44, 0x46, 0x2d]);

    test('myStatement asks for the language and returns the bytes', () async {
      final (api, adapter) = _api((r) => _pdfBody(200, pdf));

      final bytes = await api.myStatement('g1', lang: 'fa');

      final request = adapter.requests.single;
      expect((request.method, request.path), ('GET', '$_g/ledger/me/statement'));
      expect(request.uri.queryParameters, {'lang': 'fa'});
      expect(bytes, pdf);
    });

    test('fundStatement maps the error body that arrives as bytes', () async {
      final (api, _) = _api(
        (r) => _pdfBody(403, '{"error":"not_custodian"}'.codeUnits),
      );

      await expectLater(
        api.fundStatement('g1', lang: 'en'),
        throwsA(_apiError(ApiErrorCode.notCustodian)),
      );
    });

    test('an empty answer is an error', () async {
      final (api, _) = _api((r) => _pdfBody(200, const []));

      await expectLater(
        api.myStatement('g1', lang: 'fa'),
        throwsA(_apiError(ApiErrorCode.unknown)),
      );
    });
  });

  group('balance and journal', () {
    test('myBalance reads the three numbers', () async {
      final (api, adapter) = _api((r) => jsonBody(200, myBalanceJson()));

      final mine = await api.myBalance('g1');

      expect(
        (adapter.requests.single.method, adapter.requests.single.path),
        ('GET', '$_g/ledger/me'),
      );
      expect(mine.balance, -150000);
      expect(mine.deposit, 2450000);
      expect(mine.waitingForMe, 1);
    });

    test('myEntries sends limit and cursor, reads Next-Cursor', () async {
      final (api, adapter) = _api(
        (r) => jsonBody(
          200,
          [
            ledgerLineJson(),
            ledgerLineJson(
              id: 'l2',
              kind: 'cover_reversal',
              account: 'deposit',
              component: null,
              amount: 50000,
              event: null,
              transferId: 't1',
            ),
            ledgerLineJson(id: 'l3', kind: 'debt', debtId: 'd1', component: null),
            ledgerLineJson(id: 'l4', component: 'guest_held'),
          ],
          headers: {
            'next-cursor': ['c2'],
          },
        ),
      );

      final page = await api.myEntries('g1', limit: 30, cursor: 'c1');

      final request = adapter.requests.single;
      expect(request.path, '$_g/ledger/me/entries');
      expect(request.uri.queryParameters, {'limit': '30', 'cursor': 'c1'});
      expect(page.nextCursor, 'c2');
      final [first, second, third, fourth] = page.lines;
      expect(first.kind, LedgerLineKind.event);
      expect(first.account, LedgerAccount.member);
      expect(first.component, LedgerComponent.charged);
      expect(first.event?.name, 'کوه');
      expect(first.createdAt, DateTime.utc(2026, 11, 30, 9, 15));
      expect(second.kind, LedgerLineKind.coverReversal);
      expect(second.account, LedgerAccount.deposit);
      expect(second.component, isNull);
      expect(second.event, isNull);
      expect(second.transferId, 't1');
      expect(second.amount, 50000);
      expect(third.kind, LedgerLineKind.debt);
      expect(third.debtId, 'd1');
      expect(fourth.component, LedgerComponent.guestHeld);
    });

    test('myEntries without paging sends no query', () async {
      final (api, adapter) = _api((r) => jsonBody(200, <Object?>[]));

      final page = await api.myEntries('g1');

      expect(adapter.requests.single.uri.queryParameters, isEmpty);
      expect(page.lines, isEmpty);
      expect(page.nextCursor, isNull);
    });

    test('every journal kind of the contract is known', () {
      for (final wire in [
        'event',
        'event_reversal',
        'cover',
        'cover_reversal',
        'deposit',
        'refund',
        'payout',
        'payment',
        'debt',
      ]) {
        expect(LedgerLineKind.fromWire(wire).wire, wire);
      }
    });
  });

  group('settlement and fund', () {
    test('settlement reads parties and the payee account', () async {
      final (api, adapter) = _api(
        (r) => jsonBody(
          200,
          mySettlementJson(
            transfers: [
              settlementTransferJson(payee: paymentAccountJson()),
              settlementTransferJson(
                from: partyJson('fund', null),
                to: partyJson('member', 'p3'),
                amount: 90000,
              ),
            ],
          ),
        ),
      );

      final plan = await api.settlement('g1');

      expect(adapter.requests.single.path, '$_g/settlement');
      expect(plan.balance, -340000);
      final [pay, payout] = plan.transfers;
      expect(pay.from.kind, PartyKind.member);
      expect(pay.to.personId, 'p2');
      expect(pay.payeeAccount?.paymentCard, '6037991234567890');
      expect(pay.payeeAccount?.iban, 'IR120170000000123456789012');
      expect(payout.from.kind, PartyKind.fund);
      expect(payout.from.personId, isNull);
      expect(payout.payeeAccount, isNull);
    });

    test('an account with one number is kept as it is', () {
      final account = PaymentAccount.fromJson(paymentAccountJson(card: null));
      expect(account.paymentCard, isNull);
      expect(account.iban, isNotNull);
      expect(account.isEmpty, isFalse);
      expect(
        PaymentAccount.fromJson(paymentAccountJson(card: null, iban: null)).isEmpty,
        isTrue,
      );
    });

    test('fund for a member has no overview, for the custodian it has', () async {
      var custodian = false;
      final (api, adapter) = _api(
        (r) => jsonBody(
          200,
          fundJson(
            account: paymentAccountJson(),
            overview: custodian ? fundOverviewJson() : null,
            offered: 'p3',
          ),
        ),
      );

      final member = await api.fund('g1');
      custodian = true;
      final owner = await api.fund('g1');

      expect(adapter.requests.first.path, '$_g/fund');
      expect(member.custodianPersonId, 'p2');
      expect(member.custodianAccount?.iban, isNotNull);
      expect(member.myDeposit, 100000);
      expect(member.offeredPersonId, 'p3');
      expect(member.overview, isNull);
      expect(owner.overview?.cash, 900000);
      expect(owner.overview?.freeCash, 400000);
      expect(owner.overview?.deposits.map((d) => d.personId), ['p1', 'p3']);
    });

    test('fund without a custodian', () async {
      final (api, _) = _api(
        (r) => jsonBody(200, fundJson(custodian: null, myDeposit: 0)),
      );

      final fund = await api.fund('g1');

      expect(fund.custodianPersonId, isNull);
      expect(fund.custodianAccount, isNull);
    });

    test('custodian offer: put, delete and accept', () async {
      final (api, adapter) = _api(
        (r) => r.method == 'DELETE'
            ? jsonBody(204, null)
            : jsonBody(200, fundJson(offered: 'p3')),
      );

      final offered = await api.offerCustodian('g1', 'p3');
      await api.deleteCustodianOffer('g1');
      await api.acceptCustodianOffer('g1');

      final [put, delete, accept] = adapter.requests;
      expect((put.method, put.path), ('PUT', '$_g/fund/custodian-offer'));
      expect(put.body, {'person_id': 'p3'});
      expect(offered.offeredPersonId, 'p3');
      expect((delete.method, delete.path), ('DELETE', '$_g/fund/custodian-offer'));
      expect(
        (accept.method, accept.path),
        ('POST', '$_g/fund/custodian-offer/accept'),
      );
    });
  });

  group('transfers', () {
    test('list sends status, limit and cursor and reads the page', () async {
      final (api, adapter) = _api(
        (r) => jsonBody(
          200,
          [
            transferJson(canConfirm: true, canCancel: false, from: 'p2', to: 'p1'),
            transferJson(
              id: 't2',
              kind: 'refund',
              from: null,
              custodian: 'p1',
              status: 'confirmed',
              decidedAt: '2026-11-30T11:00:00Z',
              note: 'برگشت',
              canCancel: false,
            ),
          ],
          headers: {
            'next-cursor': ['n1'],
          },
        ),
      );

      final page = await api.transfers(
        'g1',
        status: LedgerStatus.pending,
        limit: 30,
        cursor: 'c1',
      );

      expect(adapter.requests.single.path, '$_g/transfers');
      expect(adapter.requests.single.uri.queryParameters, {
        'status': 'pending',
        'limit': '30',
        'cursor': 'c1',
      });
      expect(page.nextCursor, 'n1');
      final [first, second] = page.transfers;
      expect(first.kind, TransferKind.payment);
      expect(first.status, LedgerStatus.pending);
      expect(first.canConfirm, isTrue);
      expect(first.canCancel, isFalse);
      expect(second.kind, TransferKind.refund);
      expect(second.fromPersonId, isNull);
      expect(second.custodianPersonId, 'p1');
      expect(second.note, 'برگشت');
      expect(second.decidedAt, DateTime.utc(2026, 11, 30, 11));
    });

    test('create sends the client id and only the sides the kind needs', () async {
      final (api, adapter) = _api((r) => jsonBody(201, transferJson()));

      await api.createTransfer(
        'g1',
        id: 'c-1',
        kind: TransferKind.payment,
        amount: 340000,
        fromPersonId: 'p1',
        toPersonId: 'p2',
        note: 'شام',
      );
      await api.createTransfer(
        'g1',
        id: 'c-2',
        kind: TransferKind.deposit,
        amount: 1000,
        fromPersonId: 'p1',
      );
      await api.createTransfer(
        'g1',
        id: 'c-3',
        kind: TransferKind.payout,
        amount: 5000,
        toPersonId: 'p3',
      );

      final [payment, deposit, payout] = adapter.requests;
      expect((payment.method, payment.path), ('POST', '$_g/transfers'));
      expect(payment.body, {
        'id': 'c-1',
        'kind': 'payment',
        'amount': 340000,
        'from_person_id': 'p1',
        'to_person_id': 'p2',
        'note': 'شام',
      });
      expect(deposit.body, {
        'id': 'c-2',
        'kind': 'deposit',
        'amount': 1000,
        'from_person_id': 'p1',
      });
      expect(payout.body, {
        'id': 'c-3',
        'kind': 'payout',
        'amount': 5000,
        'to_person_id': 'p3',
      });
    });

    test('a retry sends the same id and body; 200 and 201 answer alike', () async {
      var calls = 0;
      final (api, adapter) = _api(
        (r) => jsonBody(++calls == 1 ? 201 : 200, transferJson(id: 'c-1')),
      );

      Future<Transfer> send() => api.createTransfer(
        'g1',
        id: 'c-1',
        kind: TransferKind.payment,
        amount: 340000,
        fromPersonId: 'p1',
        toPersonId: 'p2',
      );
      final first = await send();
      final replay = await send();

      expect(replay.id, first.id);
      expect(adapter.requests.first.body, adapter.requests.last.body);
    });

    test('confirm, reject and cancel post to their own paths', () async {
      final (api, adapter) = _api(
        (r) => jsonBody(200, transferJson(status: 'confirmed')),
      );

      await api.confirmTransfer('g1', 't 1');
      await api.rejectTransfer('g1', 't1');
      await api.cancelTransfer('g1', 't1');

      expect(
        [for (final r in adapter.requests) (r.method, r.path)],
        [
          ('POST', '$_g/transfers/t%201/confirm'),
          ('POST', '$_g/transfers/t1/reject'),
          ('POST', '$_g/transfers/t1/cancel'),
        ],
      );
    });
  });

  group('personal debts', () {
    test('list reads the page and the capability flags', () async {
      final (api, adapter) = _api(
        (r) => jsonBody(
          200,
          [debtJson(canAccept: true, canCancel: false, createdBy: 'p2')],
          headers: {
            'next-cursor': ['d2'],
          },
        ),
      );

      final page = await api.debts('g1', status: LedgerStatus.pending, limit: 30);

      expect(adapter.requests.single.path, '$_g/debts');
      expect(adapter.requests.single.uri.queryParameters, {
        'status': 'pending',
        'limit': '30',
      });
      expect(page.nextCursor, 'd2');
      final debt = page.debts.single;
      expect(debt.debtorPersonId, 'p2');
      expect(debt.creditorPersonId, 'p1');
      expect(debt.amount, 500000);
      expect(debt.status, LedgerStatus.pending);
      expect(debt.canAccept, isTrue);
      expect(debt.canCancel, isFalse);
      expect(debt.decidedAt, isNull);
    });

    test('create sends the client id; the note is left out when empty', () async {
      final (api, adapter) = _api((r) => jsonBody(201, debtJson()));

      await api.createDebt(
        'g1',
        id: 'c-9',
        debtorPersonId: 'p2',
        creditorPersonId: 'p1',
        amount: 500000,
      );

      final request = adapter.requests.single;
      expect((request.method, request.path), ('POST', '$_g/debts'));
      expect(request.body, {
        'id': 'c-9',
        'debtor_person_id': 'p2',
        'creditor_person_id': 'p1',
        'amount': 500000,
      });
    });

    test('accept, reject and cancel post to their own paths', () async {
      final (api, adapter) = _api((r) => jsonBody(200, debtJson(status: 'confirmed')));

      await api.acceptDebt('g1', 'd1');
      await api.rejectDebt('g1', 'd1');
      await api.cancelDebt('g1', 'd1');

      expect(
        [for (final r in adapter.requests) (r.method, r.path)],
        [
          ('POST', '$_g/debts/d1/accept'),
          ('POST', '$_g/debts/d1/reject'),
          ('POST', '$_g/debts/d1/cancel'),
        ],
      );
    });
  });

  group('event dong', () {
    test('reads shares, bearers and guest dues', () async {
      final (api, adapter) = _api((r) => jsonBody(200, eventDongJson()));

      final dong = await api.eventDong('g1', 'e1');

      expect(adapter.requests.single.path, '$_g/events/e1/dong');
      expect(dong.preview, isFalse);
      expect(dong.total, 1000000);
      final [attendee, guest] = dong.participants;
      expect(attendee.kind, DongParticipantKind.attendee);
      expect(attendee.guestMode, isNull);
      expect(attendee.bearerPersonId, 'p1');
      expect(attendee.share, 600000);
      expect(guest.kind, DongParticipantKind.guest);
      expect(guest.guestMode, GuestMode.self);
      expect(guest.bearerPersonId, isNull);
      final bearer = dong.bearers.single;
      expect(
        (bearer.paid, bearer.charged, bearer.guestHeld, bearer.net),
        (1000000, 600000, 400000, 400000),
      );
      expect(dong.guestDues.single.canMark, isTrue);
      expect(dong.guestDues.single.receivedAt, isNull);
    });

    test('a preview has due ids of null', () async {
      final (api, _) = _api(
        (r) => jsonBody(200, {
          ...eventDongJson(preview: true),
          'guest_dues': [guestDueJson(id: null)],
        }),
      );

      final dong = await api.eventDong('g1', 'e1');

      expect(dong.preview, isTrue);
      expect(dong.guestDues.single.id, isNull);
    });

    test('reopen answers the event, or null on 204', () async {
      var calls = 0;
      final (api, adapter) = _api(
        (r) => ++calls == 1
            ? jsonBody(200, eventJson(status: 'scheduled'))
            : jsonBody(204, null),
      );

      final event = await api.reopenEvent('g1', 'e1');
      final hidden = await api.reopenEvent('g1', 'e1');

      expect(event, isA<EventDetail>());
      expect(hidden, isNull);
      expect(
        (adapter.requests.first.method, adapter.requests.first.path),
        ('POST', '$_g/events/e1/reopen'),
      );
    });

    test('guest due: mark and unmark', () async {
      final (api, adapter) = _api(
        (r) => jsonBody(
          200,
          guestDueJson(receivedAt: r.method == 'PUT' ? '2026-11-30T12:00:00Z' : null),
        ),
      );

      final marked = await api.markGuestDueReceived('g1', 'e1', 'due1');
      final unmarked = await api.unmarkGuestDueReceived('g1', 'e1', 'due1');

      expect(
        [for (final r in adapter.requests) (r.method, r.path)],
        [
          ('PUT', '$_g/events/e1/guest-dues/due1/received'),
          ('DELETE', '$_g/events/e1/guest-dues/due1/received'),
        ],
      );
      expect(marked.receivedAt, DateTime.utc(2026, 11, 30, 12));
      expect(unmarked.receivedAt, isNull);
    });
  });

  group('errors', () {
    const codes = {
      'invalid_party': ApiErrorCode.invalidParty,
      'not_confirmer': ApiErrorCode.notConfirmer,
      'not_creator': ApiErrorCode.notCreator,
      'not_creditor': ApiErrorCode.notCreditor,
      'not_debtor': ApiErrorCode.notDebtor,
      'not_custodian': ApiErrorCode.notCustodian,
      'not_offered': ApiErrorCode.notOffered,
      'not_admin': ApiErrorCode.notAdmin,
      'invalid_transition': ApiErrorCode.invalidTransition,
      'not_pending': ApiErrorCode.notPending,
      'id_conflict': ApiErrorCode.idConflict,
      'no_custodian': ApiErrorCode.noCustodian,
      'custodian_has_cash': ApiErrorCode.custodianHasCash,
      'pending_fund_transfers': ApiErrorCode.pendingFundTransfers,
      'fund_insufficient': ApiErrorCode.fundInsufficient,
      'member_left': ApiErrorCode.memberLeft,
      'guest_due_received': ApiErrorCode.guestDueReceived,
      'not_finalized': ApiErrorCode.notFinalized,
      'open_balance': ApiErrorCode.openBalance,
      'balance_not_zero': ApiErrorCode.balanceNotZero,
      'limit_reached': ApiErrorCode.limitReached,
      'no_attendees': ApiErrorCode.noAttendees,
      'not_found': ApiErrorCode.notFound,
      'invalid_cursor': ApiErrorCode.invalidCursor,
    };

    for (final entry in codes.entries) {
      test('${entry.key} becomes ${entry.value.name}', () async {
        final (api, _) = _api((r) => errorBody(409, entry.key));

        await expectLater(
          api.confirmTransfer('g1', 't1'),
          throwsA(_apiError(entry.value)),
        );
      });
    }

    test('every code has its own Persian and English text', () {
      final unknownFa = authErrorText(
        AppLocalizationsFa(),
        const ApiException(ApiErrorCode.unknown),
      );
      final unknownEn = authErrorText(
        AppLocalizationsEn(),
        const ApiException(ApiErrorCode.unknown),
      );
      for (final code in codes.values) {
        final fa = authErrorText(AppLocalizationsFa(), ApiException(code));
        final en = authErrorText(AppLocalizationsEn(), ApiException(code));
        expect(fa, allOf(isNotEmpty, isNot(unknownFa)), reason: code.name);
        expect(en, allOf(isNotEmpty, isNot(unknownEn)), reason: code.name);
      }
    });

    test('a code the app does not know is unknown', () async {
      final (api, _) = _api((r) => errorBody(409, 'brand_new_rule'));

      await expectLater(
        api.cancelTransfer('g1', 't1'),
        throwsA(_apiError(ApiErrorCode.unknown)),
      );
    });

    test('a fraction in an amount is refused, not rounded', () async {
      final (api, _) = _api(
        (r) => jsonBody(200, {...myBalanceJson(), 'balance': 10.5}),
      );

      await expectLater(
        api.myBalance('g1'),
        throwsA(_apiError(ApiErrorCode.unknown)),
      );
    });

    test('a status the contract does not list is refused', () async {
      final (api, _) = _api((r) => jsonBody(200, transferJson(status: 'weird')));

      await expectLater(
        api.confirmTransfer('g1', 't1'),
        throwsA(_apiError(ApiErrorCode.unknown)),
      );
    });
  });

  test('bank numbers never reach a string', () {
    final account = PaymentAccount.fromJson(paymentAccountJson());
    final fund = Fund.fromJson(fundJson(account: paymentAccountJson()));

    expect(account.toString(), isNot(contains('6037')));
    expect(account.toString(), isNot(contains('IR12')));
    expect(fund.toString(), isNot(contains('6037')));
  });
}
