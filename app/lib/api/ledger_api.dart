import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';

import 'api_error.dart';
import 'event_models.dart';
import 'ledger_models.dart';

/// Typed client for the `ledger` tag of the contract (ADR-0007). Every failure
/// is thrown as an [ApiException]. The [Dio] must carry the auth interceptor.
///
/// Creates are idempotent by the client's id: the caller makes the id once
/// (when a form opens) and passes the same one on every retry.
class LedgerApi {
  LedgerApi(this._dio);

  final Dio _dio;

  /// The caller's own balance and deposit.
  Future<MyBalance> myBalance(String groupId) =>
      _object('GET', '${_group(groupId)}/ledger/me', MyBalance.fromJson);

  /// The caller's own journal lines, newest first.
  Future<LedgerLinePage> myEntries(
    String groupId, {
    int? limit,
    String? cursor,
  }) => _guard(() async {
    final response = await _send(
      'GET',
      '${_group(groupId)}/ledger/me/entries',
      query: {'limit': ?limit, 'cursor': ?cursor},
    );
    return LedgerLinePage(
      _list(response, MyLedgerLine.fromJson),
      nextCursor: response.headers.value('next-cursor'),
    );
  });

  /// The caller's own statement as a PDF. It holds names and amounts: never log
  /// or keep it.
  Future<Uint8List> myStatement(String groupId, {required String lang}) =>
      _pdf('${_group(groupId)}/ledger/me/statement', lang);

  /// The fund statement as a PDF, for the current custodian only (403
  /// `not_custodian` for anyone else).
  Future<Uint8List> fundStatement(String groupId, {required String lang}) =>
      _pdf('${_group(groupId)}/fund/statement', lang);

  Future<Uint8List> _pdf(String path, String lang) => _guard(() async {
    try {
      final response = await _dio.request<List<int>>(
        path,
        queryParameters: {'lang': lang},
        options: Options(method: 'GET', responseType: ResponseType.bytes),
      );
      final bytes = response.data;
      if (bytes == null || bytes.isEmpty) {
        throw const ApiException(ApiErrorCode.unknown);
      }
      return Uint8List.fromList(bytes);
    } on DioException catch (e) {
      // An error body is JSON, but arrives as bytes here.
      final raw = e.response?.data;
      if (raw is List<int> && raw.isNotEmpty) {
        try {
          e.response!.data = jsonDecode(utf8.decode(raw));
        } on FormatException {
          // Not JSON: the status alone decides.
        }
      }
      rethrow;
    }
  });

  /// The suggested transfers that concern the caller.
  Future<MySettlement> settlement(String groupId) => _object(
    'GET',
    '${_group(groupId)}/settlement',
    MySettlement.fromJson,
  );

  /// The group's fund as the caller may see it.
  Future<Fund> fund(String groupId) =>
      _object('GET', '${_group(groupId)}/fund', Fund.fromJson);

  /// Admins: offer the custodian role to [personId] while the fund holds money.
  Future<Fund> offerCustodian(String groupId, String personId) => _object(
    'PUT',
    '${_fund(groupId)}/custodian-offer',
    Fund.fromJson,
    data: {'person_id': personId},
  );

  /// An admin withdraws the offer, the offered member declines it.
  Future<void> deleteCustodianOffer(String groupId) =>
      _empty('DELETE', '${_fund(groupId)}/custodian-offer');

  /// The offered member takes over the fund.
  Future<Fund> acceptCustodianOffer(String groupId) => _object(
    'POST',
    '${_fund(groupId)}/custodian-offer/accept',
    Fund.fromJson,
  );

  /// Payments and fund transfers the caller may see, newest first.
  Future<TransferPage> transfers(
    String groupId, {
    LedgerStatus? status,
    int? limit,
    String? cursor,
  }) => _guard(() async {
    final response = await _send(
      'GET',
      '${_group(groupId)}/transfers',
      query: {'status': ?status?.name, 'limit': ?limit, 'cursor': ?cursor},
    );
    return TransferPage(
      _list(response, Transfer.fromJson),
      nextCursor: response.headers.value('next-cursor'),
    );
  });

  /// Records a payment (`from` and `to`), a deposit (`from` only) or, by the
  /// custodian, a refund or payout (`to` only). Idempotent by [id]; 200 (a
  /// replay) and 201 answer alike.
  Future<Transfer> createTransfer(
    String groupId, {
    required String id,
    required TransferKind kind,
    required int amount,
    String? fromPersonId,
    String? toPersonId,
    String? note,
  }) => _object(
    'POST',
    '${_group(groupId)}/transfers',
    Transfer.fromJson,
    data: {
      'id': id,
      'kind': kind.name,
      'amount': amount,
      'from_person_id': ?fromPersonId,
      'to_person_id': ?toPersonId,
      'note': ?note,
    },
  );

  /// The confirmer confirms a pending transfer (also when it already was).
  Future<Transfer> confirmTransfer(String groupId, String transferId) =>
      _transfer(groupId, transferId, 'confirm');

  /// The confirmer rejects a pending transfer.
  Future<Transfer> rejectTransfer(String groupId, String transferId) =>
      _transfer(groupId, transferId, 'reject');

  /// The creator withdraws a pending transfer.
  Future<Transfer> cancelTransfer(String groupId, String transferId) =>
      _transfer(groupId, transferId, 'cancel');

  /// The receipt of a transfer with a fresh URL; `not_found` when it has none.
  Future<TransferReceipt> transferReceipt(String groupId, String transferId) =>
      _object(
        'GET',
        _receipt(groupId, transferId),
        TransferReceipt.fromJson,
      );

  /// Not idempotent: after a lost answer read the transfer before retrying.
  /// The file name is a fixed one and says nothing about the original file.
  Future<Transfer> addTransferReceipt(
    String groupId,
    String transferId,
    Uint8List bytes,
  ) => _guard(() async {
    final response = await _dio.post<Object?>(
      _receipt(groupId, transferId),
      data: FormData.fromMap({
        'file': MultipartFile.fromBytes(bytes, filename: 'receipt'),
      }),
      options: Options(sendTimeout: const Duration(minutes: 2)),
    );
    return Transfer.fromJson(
      Map<String, Object?>.from(_decode(response.data)! as Map),
    );
  });

  Future<Transfer> deleteTransferReceipt(
    String groupId,
    String transferId,
    String receiptId,
  ) => _object(
    'DELETE',
    '${_receipt(groupId, transferId)}/${Uri.encodeComponent(receiptId)}',
    Transfer.fromJson,
  );

  /// Personal debts where the caller is debtor or creditor, newest first.
  Future<DebtPage> debts(
    String groupId, {
    LedgerStatus? status,
    int? limit,
    String? cursor,
  }) => _guard(() async {
    final response = await _send(
      'GET',
      '${_group(groupId)}/debts',
      query: {'status': ?status?.name, 'limit': ?limit, 'cursor': ?cursor},
    );
    return DebtPage(
      _list(response, Debt.fromJson),
      nextCursor: response.headers.value('next-cursor'),
    );
  });

  /// The caller is the debtor (confirmed at once) or the creditor (pending
  /// until the debtor accepts). Idempotent by [id].
  Future<Debt> createDebt(
    String groupId, {
    required String id,
    required String debtorPersonId,
    required String creditorPersonId,
    required int amount,
    String? note,
  }) => _object(
    'POST',
    '${_group(groupId)}/debts',
    Debt.fromJson,
    data: {
      'id': id,
      'debtor_person_id': debtorPersonId,
      'creditor_person_id': creditorPersonId,
      'amount': amount,
      'note': ?note,
    },
  );

  /// The debtor accepts a pending debt.
  Future<Debt> acceptDebt(String groupId, String debtId) =>
      _debt(groupId, debtId, 'accept');

  /// The debtor rejects a pending debt.
  Future<Debt> rejectDebt(String groupId, String debtId) =>
      _debt(groupId, debtId, 'reject');

  /// The creditor withdraws a pending debt.
  Future<Debt> cancelDebt(String groupId, String debtId) =>
      _debt(groupId, debtId, 'cancel');

  /// Each person's share of the event: a preview while it is scheduled, the
  /// result from the snapshot once finalized.
  Future<EventDong> eventDong(String groupId, String eventId) => _object(
    'GET',
    '${_event(groupId, eventId)}/dong',
    EventDong.fromJson,
  );

  /// Returns a finalized event to scheduled and reverses its ledger entries.
  /// Null when the reopen is saved but the caller can no longer see the event
  /// (204).
  Future<EventDetail?> reopenEvent(String groupId, String eventId) =>
      _guard(() async {
        final response = await _send(
          'POST',
          '${_event(groupId, eventId)}/reopen',
        );
        final body = _decode(response.data);
        if (response.statusCode == 204 || body == null) return null;
        return EventDetail.fromJson(Map<String, Object?>.from(body as Map));
      });

  /// The creditor marks a guest due as received (idempotent).
  Future<GuestDue> markGuestDueReceived(
    String groupId,
    String eventId,
    String dueId,
  ) => _object(
    'PUT',
    _received(groupId, eventId, dueId),
    GuestDue.fromJson,
  );

  /// The creditor removes the received mark (idempotent).
  Future<GuestDue> unmarkGuestDueReceived(
    String groupId,
    String eventId,
    String dueId,
  ) => _object(
    'DELETE',
    _received(groupId, eventId, dueId),
    GuestDue.fromJson,
  );

  static String _group(String groupId) =>
      '/v1/groups/${Uri.encodeComponent(groupId)}';

  static String _fund(String groupId) => '${_group(groupId)}/fund';

  static String _receipt(String groupId, String transferId) =>
      '${_group(groupId)}/transfers/${Uri.encodeComponent(transferId)}/receipt';

  static String _event(String groupId, String eventId) =>
      '${_group(groupId)}/events/${Uri.encodeComponent(eventId)}';

  static String _received(String groupId, String eventId, String dueId) =>
      '${_event(groupId, eventId)}/guest-dues/${Uri.encodeComponent(dueId)}'
      '/received';

  Future<Transfer> _transfer(String groupId, String transferId, String action) =>
      _object(
        'POST',
        '${_group(groupId)}/transfers/${Uri.encodeComponent(transferId)}'
            '/$action',
        Transfer.fromJson,
      );

  Future<Debt> _debt(String groupId, String debtId, String action) => _object(
    'POST',
    '${_group(groupId)}/debts/${Uri.encodeComponent(debtId)}/$action',
    Debt.fromJson,
  );

  Future<Response<Object?>> _send(
    String method,
    String path, {
    Object? data,
    Map<String, Object?>? query,
  }) => _dio.request<Object?>(
    path,
    data: data,
    queryParameters: query,
    options: Options(method: method),
  );

  Future<T> _object<T>(
    String method,
    String path,
    T Function(Map<String, Object?>) parse, {
    Object? data,
  }) => _guard(() async {
    final response = await _send(method, path, data: data);
    return parse(Map<String, Object?>.from(_decode(response.data)! as Map));
  });

  Future<void> _empty(String method, String path) => _guard(() async {
    await _send(method, path);
  });

  static List<T> _list<T>(
    Response<Object?> response,
    T Function(Map<String, Object?>) parse,
  ) => [
    for (final item in _decode(response.data)! as List)
      parse(Map<String, Object?>.from(item as Map)),
  ];

  /// The decoded JSON body, null when the response has none.
  static Object? _decode(Object? body) {
    if (body is! String) return body;
    return body.isEmpty ? null : jsonDecode(body);
  }

  /// Turns every failure into an [ApiException].
  Future<T> _guard<T>(Future<T> Function() operation) async {
    try {
      return await operation();
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    } on FormatException {
      throw const ApiException(ApiErrorCode.unknown);
    } on TypeError {
      throw const ApiException(ApiErrorCode.unknown);
    }
  }
}
