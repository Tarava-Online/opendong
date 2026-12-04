import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:chat_kit/chat_kit.dart';

const ref = ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 's1');
const me = 'me';

ChatMessage msg(
  String id,
  int seq,
  int rev, {
  String? body,
  String sender = 'u1',
  String senderName = 'Sara',
  String? clientMsgId,
  ReplyPreview? replyTo,
  List<Mention> mentions = const [],
  List<Reaction> reactions = const [],
  bool tombstone = false,
  DateTime? createdAt,
  DateTime? editedAt,
  bool senderDeleted = false,
}) =>
    ChatMessage(
      id: id,
      seq: seq,
      rev: rev,
      clientMsgId: clientMsgId ?? 'c-$id',
      sender: senderDeleted
          ? ChatSender(name: senderName, deleted: true)
          : ChatSender(userId: sender, name: senderName),
      body: tombstone ? null : (body ?? 'body $id'),
      mentions: tombstone ? const [] : mentions,
      replyTo: tombstone ? null : replyTo,
      reactions: tombstone ? const [] : reactions,
      createdAt: createdAt ?? DateTime.utc(2026, 12, 4, 10, seq % 60),
      editedAt: editedAt,
      deletedAt: tombstone ? DateTime.utc(2026, 12, 4, 11) : null,
      deletedBy: tombstone ? 'self' : null,
    );

ConversationState state({
  int rev = 0,
  int lastSeq = 0,
  int my = 0,
  int others = 0,
  int unread = 0,
  bool canPost = true,
  bool canModerate = false,
  String? readOnly,
  ChatPin? pin,
}) =>
    ConversationState(
      kind: 'event',
      subjectId: 's1',
      rev: rev,
      lastSeq: lastSeq,
      myReadSeq: my,
      othersReadSeq: others,
      unread: unread,
      canPost: canPost,
      canModerate: canModerate,
      readOnlyReason: readOnly,
      pin: pin,
    );

ConversationState _defaultState() => state();

ChatPin pinOf(ChatMessage m) =>
    ChatPin(message: m, pinnedAt: DateTime.utc(2026, 12, 4), pinnedByUserId: 'u1');

ChangePage changePage(List<ChatChange> items,
        {required int rev, int? next, bool more = false, int my = 0, int others = 0}) =>
    ChangePage(
        changes: items,
        rev: rev,
        nextRev: next ?? rev,
        hasMore: more,
        myReadSeq: my,
        othersReadSeq: others);

class FakeAuth implements ChatAuth {
  final StreamController<void> ended = StreamController<void>.broadcast();
  bool refreshResult = true;
  int refreshCalls = 0;

  @override
  String get userId => me;

  @override
  Stream<void> get sessionEnded => ended.stream;

  @override
  Future<bool> refresh() async {
    refreshCalls++;
    return refreshResult;
  }
}

class RecordingEvictor implements ChatCacheEvictor {
  final List<String> ids = [];
  @override
  void messageRemoved(String messageId) => ids.add(messageId);
}

/// A scripted transport. Every call is recorded in [calls] (ids and numbers
/// only, never bodies).
class FakeTransport implements ChatTransport {
  final List<String> calls = [];

  Future<ConversationState> Function() onState = () async => _defaultState();
  Future<MessagePage> Function(int? beforeSeq, int limit) onMessages =
      (b, l) async => const MessagePage(messages: [], hasMore: false, rev: 0);
  Future<ChangePage> Function(int after, int limit) onChanges =
      (a, l) async => changePage(const [], rev: a);
  Future<List<ChatMember>> Function() onMembers = () async => const [];
  Future<ChatMessage> Function(OutgoingMessage m) onSend =
      (m) async => throw const ChatFailure.offline();
  Future<ChatMessage> Function(String id, String body, List<MentionInput> mentions)
      onEdit = (i, b, m) async => throw const ChatFailure.offline();
  Future<ChatMessage> Function(String id) onDelete =
      (i) async => throw const ChatFailure.offline();
  Future<void> Function(String id) onHide = (i) async {};
  Future<ChatMessage> Function(String id, String key, bool on) onReaction =
      (i, k, o) async => throw const ChatFailure.offline();
  Future<ConversationState> Function(String? id) onPin =
      (i) async => _defaultState();
  Future<ReadState> Function(int seq) onMarkRead =
      (s) async => ReadState(myReadSeq: s, othersReadSeq: 0, unread: 0);
  Future<String> Function() onTicket = () async => 'odw1_ticket';

  /// The bodies of every send attempt, in order (test-only).
  final List<OutgoingMessage> sent = [];

  @override
  Future<ConversationState> state(ConversationRef r) {
    calls.add('state');
    return onState();
  }

  @override
  Future<List<ConversationSummary>> summaries(String tenantId) async => const [];

  @override
  Future<MessagePage> messages(ConversationRef r,
      {int? beforeSeq, int limit = 50}) {
    calls.add('messages:${beforeSeq ?? '-'}');
    return onMessages(beforeSeq, limit);
  }

  @override
  Future<ChangePage> changes(ConversationRef r,
      {required int after, int limit = 100}) {
    calls.add('changes:$after');
    return onChanges(after, limit);
  }

  @override
  Future<List<ChatMember>> members(ConversationRef r) {
    calls.add('members');
    return onMembers();
  }

  @override
  Future<ChatMessage> send(ConversationRef r, OutgoingMessage message) {
    calls.add('send:${message.clientMsgId}');
    sent.add(message);
    return onSend(message);
  }

  @override
  Future<ChatMessage> edit(ConversationRef r, String messageId, String body,
      List<MentionInput> mentions) {
    calls.add('edit:$messageId');
    return onEdit(messageId, body, mentions);
  }

  @override
  Future<ChatMessage> deleteForEveryone(ConversationRef r, String messageId) {
    calls.add('delete:$messageId');
    return onDelete(messageId);
  }

  @override
  Future<void> deleteForMe(ConversationRef r, String messageId) {
    calls.add('hide:$messageId');
    return onHide(messageId);
  }

  @override
  Future<ChatMessage> setReaction(
      ConversationRef r, String messageId, String reaction, bool on) {
    calls.add('react:$messageId:$reaction:$on');
    return onReaction(messageId, reaction, on);
  }

  @override
  Future<ConversationState> setPin(ConversationRef r, String? messageId) {
    calls.add('pin:${messageId ?? '-'}');
    return onPin(messageId);
  }

  @override
  Future<ReadState> markRead(ConversationRef r, int lastReadSeq) {
    calls.add('read:$lastReadSeq');
    return onMarkRead(lastReadSeq);
  }

  @override
  Future<String> socketTicket() {
    calls.add('ticket');
    return onTicket();
  }
}

class FakeSocket implements ChatSocket {
  final StreamController<String> _frames = StreamController<String>();
  final Completer<ChatSocketClose> _closed = Completer<ChatSocketClose>();
  final List<Map<String, Object?>> sent = [];
  int? closedByClientWith;

  @override
  Stream<String> get frames => _frames.stream;

  @override
  void send(String frame) => sent.add(jsonDecode(frame) as Map<String, Object?>);

  @override
  Future<void> close([int? code, String? reason]) async {
    closedByClientWith = code;
    serverClose(code ?? 1000);
  }

  @override
  Future<ChatSocketClose> get closed => _closed.future;

  void serverSend(Map<String, Object?> frame) => _frames.add(jsonEncode(frame));
  void serverSendRaw(String text) => _frames.add(text);

  void serverClose(int code) {
    if (!_closed.isCompleted) _closed.complete(ChatSocketClose(code));
    if (!_frames.isClosed) unawaited(_frames.close());
  }

  List<String> get types => [for (final f in sent) f['t'] as String];
  Iterable<Map<String, Object?>> framesOf(String t) =>
      sent.where((f) => f['t'] == t);
}

class FakeSocketFactory implements ChatSocketFactory {
  final List<FakeSocket> sockets = [];
  bool failNext = false;

  FakeSocket get last => sockets.last;

  @override
  Future<ChatSocket> open() async {
    if (failNext) {
      failNext = false;
      throw const ChatFailure.offline();
    }
    final s = FakeSocket();
    sockets.add(s);
    return s;
  }
}

/// nextDouble() == 1.0: jitter factor 1.0, so delays are the exact table.
class FullRandom implements Random {
  @override
  bool nextBool() => true;
  @override
  double nextDouble() => 1.0;
  @override
  int nextInt(int max) => 0;
}

Future<void> settle() async {
  for (var i = 0; i < 20; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}
