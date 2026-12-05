/// Error codes of the chat contract (`{"error": "<code>"}`), plus the socket
/// codes that share names. Unknown codes map to [unknown].
enum ChatErrorCode {
  invalidMessage('invalid_message'),
  invalidMention('invalid_mention'),
  invalidReaction('invalid_reaction'),
  unauthenticated('unauthenticated'),
  chatReadOnly('chat_read_only'),
  notMessageEditor('not_message_editor'),
  notAdmin('not_admin'),
  notFound('not_found'),
  senderDeleted('sender_deleted'),
  messageDeleted('message_deleted'),
  editWindowClosed('edit_window_closed'),
  clientMsgIdConflict('client_msg_id_conflict'),
  alreadyPinned('already_pinned'),
  limitReached('limit_reached'),
  rateLimited('rate_limited'),
  unavailable('unavailable'),
  unknown('unknown');

  const ChatErrorCode(this.wire);

  final String wire;

  static ChatErrorCode parse(Object? value) {
    for (final c in values) {
      if (c.wire == value && c != unknown) return c;
    }
    return unknown;
  }
}

/// A failed transport call. Carries no message text or user data.
class ChatFailure implements Exception {
  const ChatFailure({
    required this.status,
    this.code = ChatErrorCode.unknown,
    this.retryAfter,
    this.offline = false,
  });

  /// No network (no HTTP status).
  const ChatFailure.offline()
      : status = 0,
        code = ChatErrorCode.unknown,
        retryAfter = null,
        offline = true;

  final int status;
  final ChatErrorCode code;
  final Duration? retryAfter;
  final bool offline;

  bool get isNotFound => status == 404;

  /// Network errors, 5xx (503 included) and 429 are retried by the outbox.
  bool get isRetryable => offline || status >= 500 || status == 429 || status == 401;

  @override
  String toString() => 'ChatFailure($status, ${code.wire}${offline ? ', offline' : ''})';
}
