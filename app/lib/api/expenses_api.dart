import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';

import 'api_error.dart';
import 'expense_models.dart';

/// Typed client for the `expenses` tag of the contract. Every failure is
/// thrown as an [ApiException]. The [Dio] must carry the auth interceptor.
class ExpensesApi {
  ExpensesApi(this._dio);

  final Dio _dio;

  /// The event's live expenses and their total.
  Future<ExpenseList> expenses(String groupId, String eventId) =>
      _guard(() async {
        final response = await _send('GET', _expenses(groupId, eventId));
        return ExpenseList.fromJson(_object(response));
      });

  /// Idempotent by `body['id']`: a retry sends the same id and body. 200 (a
  /// replay) and 201 answer alike.
  Future<Expense> create(
    String groupId,
    String eventId,
    Map<String, Object?> body,
  ) => _expenseOf('POST', _expenses(groupId, eventId), data: body);

  Future<Expense> expense(String groupId, String eventId, String expenseId) =>
      _expenseOf('GET', _expense(groupId, eventId, expenseId));

  /// [body] is the whole expense with the `version` it was read at.
  Future<Expense> update(
    String groupId,
    String eventId,
    String expenseId,
    Map<String, Object?> body,
  ) => _expenseOf('PUT', _expense(groupId, eventId, expenseId), data: body);

  Future<void> delete(
    String groupId,
    String eventId,
    String expenseId, {
    required int version,
  }) => _guard(() async {
    await _send(
      'DELETE',
      _expense(groupId, eventId, expenseId),
      query: {'version': version},
    );
  });

  Future<ExpenseHistoryPage> history(
    String groupId,
    String eventId,
    String expenseId, {
    int? limit,
    String? cursor,
  }) => _guard(() async {
    final response = await _send(
      'GET',
      '${_expense(groupId, eventId, expenseId)}/history',
      query: {'limit': ?limit, 'cursor': ?cursor},
    );
    return ExpenseHistoryPage([
      for (final item in _decode(response.data)! as List)
        ExpenseRevision.fromJson(Map<String, Object?>.from(item as Map)),
    ], nextCursor: response.headers.value('next-cursor'));
  });

  /// Not idempotent: after a lost answer read the expense before retrying.
  /// The file name is a fixed one and says nothing about the original file.
  Future<Expense> addReceipt(
    String groupId,
    String eventId,
    String expenseId,
    Uint8List bytes,
  ) => _expenseOf(
    'POST',
    '${_expense(groupId, eventId, expenseId)}/receipts',
    data: FormData.fromMap({
      'file': MultipartFile.fromBytes(bytes, filename: 'receipt'),
    }),
    sendTimeout: const Duration(minutes: 2),
  );

  Future<Expense> deleteReceipt(
    String groupId,
    String eventId,
    String expenseId,
    String receiptId,
  ) => _expenseOf(
    'DELETE',
    '${_expense(groupId, eventId, expenseId)}'
        '/receipts/${Uri.encodeComponent(receiptId)}',
  );

  static String _expenses(String groupId, String eventId) =>
      '/v1/groups/${Uri.encodeComponent(groupId)}'
      '/events/${Uri.encodeComponent(eventId)}/expenses';

  static String _expense(String groupId, String eventId, String expenseId) =>
      '${_expenses(groupId, eventId)}/${Uri.encodeComponent(expenseId)}';

  Future<Response<Object?>> _send(
    String method,
    String path, {
    Object? data,
    Map<String, Object?>? query,
    Duration? sendTimeout,
  }) => _dio.request<Object?>(
    path,
    data: data,
    queryParameters: query,
    options: Options(method: method, sendTimeout: sendTimeout),
  );

  Future<Expense> _expenseOf(
    String method,
    String path, {
    Object? data,
    Duration? sendTimeout,
  }) => _guard(() async {
    final response = await _send(
      method,
      path,
      data: data,
      sendTimeout: sendTimeout,
    );
    return Expense.fromJson(_object(response));
  });

  static Map<String, Object?> _object(Response<Object?> response) =>
      Map<String, Object?>.from(_decode(response.data)! as Map);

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
