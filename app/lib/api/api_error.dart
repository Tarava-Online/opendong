import 'package:dio/dio.dart';

/// Machine codes of the contract's `Error` body (`contract/openapi.yaml`),
/// plus client-side kinds that have no server code.
enum ApiErrorCode {
  invalidPhone('invalid_phone'),
  weakPassword('weak_password'),
  invalidDisplayName('invalid_display_name'),
  invalidEmail('invalid_email'),
  invalidCode('invalid_code'),
  invalidCard('invalid_card'),
  invalidIban('invalid_iban'),
  unsupportedImage('unsupported_image'),
  tooLarge('too_large'),
  phoneUnavailable('phone_unavailable'),
  invalidCredentials('invalid_credentials'),
  wrongPassword('wrong_password'),
  invalidToken('invalid_token'),
  unauthenticated('unauthenticated'),
  notFound('not_found'),
  rateLimited('rate_limited'),
  balanceNotZero('balance_not_zero'),
  unavailable('unavailable'),
  invalidGroupName('invalid_group_name'),
  invalidField('invalid_field'),
  invalidPerson('invalid_person'),
  notAdmin('not_admin'),
  lastAdmin('last_admin'),
  bearerChain('bearer_chain'),
  bearerNotAllowed('bearer_not_allowed'),
  guardianNotAllowed('guardian_not_allowed'),
  requestClosed('request_closed'),
  requestDeclined('request_declined'),
  invalidInvite('invalid_invite'),
  limitReached('limit_reached'),
  invalidEventName('invalid_event_name'),
  invalidDates('invalid_dates'),
  invalidLocation('invalid_location'),
  invalidCursor('invalid_cursor'),
  invalidBearer('invalid_bearer'),
  invalidSponsor('invalid_sponsor'),
  invalidOrganizer('invalid_organizer'),
  invalidTransition('invalid_transition'),
  notEditable('not_editable'),
  notTransferSide('not_transfer_side'),
  notReceiptUploader('not_receipt_uploader'),
  eventNotStarted('event_not_started'),
  noAttendees('no_attendees'),
  wouldLoseAccess('would_lose_access'),
  invalidExpenseTitle('invalid_expense_title'),
  invalidLine('invalid_line'),
  invalidAmount('invalid_amount'),
  invalidPayer('invalid_payer'),
  payerSumMismatch('payer_sum_mismatch'),
  notExpenseEditor('not_expense_editor'),
  staleVersion('stale_version'),
  expenseIdConflict('expense_id_conflict'),
  attendeeIsPayer('attendee_is_payer'),
  memberIsPayer('member_is_payer'),
  eventHasExpenses('event_has_expenses'),
  invalidParty('invalid_party'),
  notConfirmer('not_confirmer'),
  notCreator('not_creator'),
  notCreditor('not_creditor'),
  notDebtor('not_debtor'),
  notCustodian('not_custodian'),
  notOffered('not_offered'),
  notPending('not_pending'),
  idConflict('id_conflict'),
  noCustodian('no_custodian'),
  custodianHasCash('custodian_has_cash'),
  pendingFundTransfers('pending_fund_transfers'),
  fundInsufficient('fund_insufficient'),
  memberLeft('member_left'),
  guestDueReceived('guest_due_received'),
  notFinalized('not_finalized'),
  openBalance('open_balance'),
  pushDisabled('push_disabled'),
  invalidPushEndpoint('invalid_push_endpoint'),
  unknownSku('unknown_sku'),
  purchaseNotValid('purchase_not_valid'),
  purchaseNotFound('purchase_not_found'),
  purchaseBoundToAnotherAccount('purchase_bound_to_another_account'),
  billingUnavailable('billing_unavailable'),
  unsupportedFile('unsupported_file'),
  notAttendee('not_attendee'),
  notFileEditor('not_file_editor'),
  eventStorageFull('event_storage_full'),
  groupStorageFull('group_storage_full'),
  serverStorageFull('server_storage_full'),
  uploadIdConflict('upload_id_conflict'),
  mediaNotPaid('media_not_paid'),
  invalidGiftCode('invalid_gift_code'),
  giftUsedUp('gift_used_up'),
  giftAccountUsed('gift_account_used'),
  giftGroupUsed('gift_group_used'),
  giftActive('gift_active'),
  giftPhotosOnly('gift_photos_only'),
  giftFull('gift_full'),
  emailNotVerified('email_not_verified'),

  /// 422: the body did not match the schema (FastAPI `detail` list).
  validation('validation'),

  /// No answer from the server (offline, DNS, TLS, timeout).
  network('network'),

  /// Anything the client does not know.
  unknown('unknown');

  const ApiErrorCode(this.wire);

  final String wire;

  static ApiErrorCode fromWire(Object? value) {
    for (final code in values) {
      if (code.wire == value && code != validation && code != network) {
        return code;
      }
    }
    return unknown;
  }
}

const _codedUnprocessable = {
  ApiErrorCode.invalidPushEndpoint,
  ApiErrorCode.unknownSku,
  ApiErrorCode.purchaseNotValid,
  ApiErrorCode.purchaseNotFound,
};

/// Any failed API call, already classified. Never carries request bodies.
class ApiException implements Exception {
  const ApiException(this.code, {this.statusCode, this.retryAfterSeconds});

  final ApiErrorCode code;
  final int? statusCode;

  /// Value of the `Retry-After` header (seconds) on a 429, when present.
  final int? retryAfterSeconds;

  /// Classifies a Dio failure. An [ApiException] already wrapped by the auth
  /// interceptor is passed through unchanged.
  factory ApiException.fromDio(DioException e) {
    final inner = e.error;
    if (inner is ApiException) return inner;
    final response = e.response;
    if (response == null) {
      return const ApiException(ApiErrorCode.network);
    }
    final status = response.statusCode;
    final data = response.data;
    var code = ApiErrorCode.unknown;
    if (status == 422) {
      // The 422 answers that carry a code of their own (ADR-0008, ADR-0011);
      // any other 422 is a schema error.
      final named = data is Map
          ? ApiErrorCode.fromWire(data['error'])
          : ApiErrorCode.unknown;
      code = _codedUnprocessable.contains(named)
          ? named
          : ApiErrorCode.validation;
    } else if (data is Map && data['error'] is String) {
      code = ApiErrorCode.fromWire(data['error']);
    }
    int? retryAfter;
    // A proxy in front of the server may reject an upload without the
    // contract's error body.
    if (code == ApiErrorCode.unknown && status == 413) {
      code = ApiErrorCode.tooLarge;
    } else if (code == ApiErrorCode.unknown && status == 415) {
      code = ApiErrorCode.unsupportedImage;
    }
    if (code == ApiErrorCode.rateLimited) {
      retryAfter = int.tryParse(response.headers.value('retry-after') ?? '');
    }
    return ApiException(
      code,
      statusCode: status,
      retryAfterSeconds: retryAfter,
    );
  }

  @override
  String toString() => 'ApiException(${code.wire}, status: $statusCode)';
}
