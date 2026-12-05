import 'package:chat_kit/chat_kit.dart';
import 'package:dio/dio.dart';

import '../api/api_error.dart';

/// [ChatTransport] over the app's [Dio] (which carries the auth interceptor:
/// bearer header, one refresh at a time, retry once after a 401).
///
/// Every failure is thrown as a [ChatFailure]; it never carries a body, a name
/// or a token. Credentials only travel in the `Authorization` header, never in
/// a URL; the socket ticket is requested here, over HTTPS.
class DioChatTransport implements ChatTransport {
  DioChatTransport(this._dio);

  final Dio _dio;

  static String _seg(String s) => Uri.encodeComponent(s);

  static String _conv(ConversationRef r) =>
      '/v1/groups/${_seg(r.tenantId)}/chats/${_seg(r.kind)}/${_seg(r.subjectId)}';

  @override
  Future<ConversationState> state(ConversationRef ref) =>
      _call('GET', _conv(ref), ConversationState.fromJson);

  @override
  Future<List<ConversationSummary>> summaries(String tenantId) => _call(
    'GET',
    '/v1/groups/${_seg(tenantId)}/chats',
    (json) => [
      for (final item in json is List ? json : const [])
        ConversationSummary.fromJson(item),
    ],
  );

  @override
  Future<MessagePage> messages(
    ConversationRef ref, {
    int? beforeSeq,
    int limit = 50,
  }) => _call(
    'GET',
    '${_conv(ref)}/messages',
    MessagePage.fromJson,
    query: {'before_seq': ?beforeSeq, 'limit': limit},
  );

  @override
  Future<ChangePage> changes(
    ConversationRef ref, {
    required int after,
    int limit = 100,
  }) => _call(
    'GET',
    '${_conv(ref)}/changes',
    ChangePage.fromJson,
    query: {'after': after, 'limit': limit},
  );

  @override
  Future<List<ChatMember>> members(ConversationRef ref) => _call(
    'GET',
    '${_conv(ref)}/members',
    (json) => [
      for (final item in json is List ? json : const []) ChatMember.fromJson(item),
    ],
  );

  @override
  Future<ChatMessage> send(ConversationRef ref, OutgoingMessage message) =>
      _call(
        'POST',
        '${_conv(ref)}/messages',
        ChatMessage.fromJson,
        data: message.toJson(),
      );

  @override
  Future<ChatMessage> edit(
    ConversationRef ref,
    String messageId,
    String body,
    List<MentionInput> mentions,
  ) => _call(
    'PATCH',
    '${_conv(ref)}/messages/${_seg(messageId)}',
    ChatMessage.fromJson,
    data: {
      'body': body,
      'mentions': [for (final m in mentions) m.toJson()],
    },
  );

  @override
  Future<ChatMessage> deleteForEveryone(ConversationRef ref, String messageId) =>
      _call(
        'DELETE',
        '${_conv(ref)}/messages/${_seg(messageId)}',
        ChatMessage.fromJson,
      );

  @override
  Future<void> deleteForMe(ConversationRef ref, String messageId) => _call(
    'PUT',
    '${_conv(ref)}/messages/${_seg(messageId)}/hidden',
    (_) {},
  );

  @override
  Future<ChatMessage> setReaction(
    ConversationRef ref,
    String messageId,
    String reaction,
    bool on,
  ) => _call(
    on ? 'PUT' : 'DELETE',
    '${_conv(ref)}/messages/${_seg(messageId)}/reactions/${_seg(reaction)}',
    ChatMessage.fromJson,
  );

  @override
  Future<ConversationState> setPin(ConversationRef ref, String? messageId) =>
      _call(
        messageId == null ? 'DELETE' : 'PUT',
        '${_conv(ref)}/pin',
        ConversationState.fromJson,
        data: messageId == null ? null : {'message_id': messageId},
      );

  @override
  Future<ReadState> markRead(ConversationRef ref, int lastReadSeq) => _call(
    'PUT',
    '${_conv(ref)}/read',
    ReadState.fromJson,
    data: {'last_read_seq': lastReadSeq},
  );

  @override
  Future<String> socketTicket() => _call('POST', '/v1/chat/ws-ticket', (json) {
    final ticket = json is Map ? json['ticket'] : null;
    if (ticket is! String || ticket.isEmpty) throw const FormatException();
    return ticket;
  });

  Future<T> _call<T>(
    String method,
    String path,
    T Function(Object? json) parse, {
    Map<String, Object?>? query,
    Object? data,
  }) async {
    final Response<Object?> response;
    try {
      response = await _dio.request<Object?>(
        path,
        queryParameters: query,
        data: data,
        options: Options(method: method),
      );
    } on DioException catch (e) {
      throw failureOf(e);
    }
    try {
      return parse(response.data);
    } on Object {
      // A 2xx whose body is not what the contract says: not retryable, and
      // nothing of the body is kept.
      throw const ChatFailure(status: 422);
    }
  }

  /// Maps a Dio failure to a [ChatFailure] (public for tests).
  static ChatFailure failureOf(DioException e) {
    final inner = e.error;
    final response = e.response;
    if (response == null) {
      // The interceptor wraps a failed refresh as an ApiException.
      if (inner is ApiException &&
          inner.code != ApiErrorCode.network &&
          inner.statusCode != null) {
        return ChatFailure(status: inner.statusCode!);
      }
      return const ChatFailure.offline();
    }
    final status = response.statusCode ?? 0;
    final retry = int.tryParse(response.headers.value('retry-after') ?? '');
    return ChatFailure(
      status: status,
      code: parseErrorBody(response.data),
      retryAfter: retry == null || retry < 0 ? null : Duration(seconds: retry),
    );
  }
}
