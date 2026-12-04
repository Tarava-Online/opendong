import 'dart:async';

import 'models.dart';

/// Every REST operation of the contract. Implementations map HTTP errors to
/// [ChatFailure] (and no network to `ChatFailure.offline()`), and refresh
/// tokens themselves.
abstract class ChatTransport {
  Future<ConversationState> state(ConversationRef ref);
  Future<List<ConversationSummary>> summaries(String tenantId);
  Future<MessagePage> messages(ConversationRef ref,
      {int? beforeSeq, int limit = 50});
  Future<ChangePage> changes(ConversationRef ref,
      {required int after, int limit = 100});
  Future<List<ChatMember>> members(ConversationRef ref);

  /// 201 and 200 (replay) both return the stored message.
  Future<ChatMessage> send(ConversationRef ref, OutgoingMessage message);
  Future<ChatMessage> edit(ConversationRef ref, String messageId, String body,
      List<MentionInput> mentions);
  Future<ChatMessage> deleteForEveryone(ConversationRef ref, String messageId);
  Future<void> deleteForMe(ConversationRef ref, String messageId);
  Future<ChatMessage> setReaction(
      ConversationRef ref, String messageId, String reaction, bool on);

  /// [messageId] null removes the pin.
  Future<ConversationState> setPin(ConversationRef ref, String? messageId);
  Future<ReadState> markRead(ConversationRef ref, int lastReadSeq);

  /// `POST /v1/chat/ws-ticket`; returns the ticket string.
  Future<String> socketTicket();
}

/// Close information of a socket.
class ChatSocketClose {
  const ChatSocketClose(this.code, [this.reason]);
  final int? code;
  final String? reason;
}

/// A connected WebSocket carrying text frames only.
abstract class ChatSocket {
  /// Text frames. Done when the connection is closed.
  Stream<String> get frames;
  void send(String frame);
  Future<void> close([int? code, String? reason]);

  /// Completes when the connection has ended.
  Future<ChatSocketClose> get closed;
}

abstract class ChatSocketFactory {
  /// Opens the socket (no credentials in the URL; the ticket goes in the
  /// first frame).
  Future<ChatSocket> open();
}

abstract class ChatAuth {
  String get userId;

  /// Emits when the session is over (logout, revocation, expiry).
  Stream<void> get sessionEnded;

  /// Refreshes the tokens; false if that failed (session over).
  Future<bool> refresh();
}

abstract class ChatClock {
  DateTime now();
  Timer timer(Duration d, void Function() f);
}

class SystemChatClock implements ChatClock {
  const SystemChatClock();
  @override
  DateTime now() => DateTime.now();
  @override
  Timer timer(Duration d, void Function() f) => Timer(d, f);
}

/// Called with a message id when a tombstone or a hide removes a message, so
/// the app can delete cached files (images, phase 2).
abstract class ChatCacheEvictor {
  void messageRemoved(String messageId);
}

class NoopChatCacheEvictor implements ChatCacheEvictor {
  const NoopChatCacheEvictor();
  @override
  void messageRemoved(String messageId) {}
}
