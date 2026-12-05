import 'errors.dart';
import 'reactions.dart';
import 'text_offsets.dart';

// Tolerant parsing helpers: unknown fields are ignored, absent optional
// fields are null, wrong types fall back to a neutral value.
String? _s(Object? v) => v is String ? v : null;
int _i(Object? v, [int d = 0]) => v is num ? v.toInt() : d;
bool _b(Object? v, [bool d = false]) => v is bool ? v : d;
Map<String, Object?>? _m(Object? v) =>
    v is Map ? v.cast<String, Object?>() : null;
List<Object?> _l(Object? v) => v is List ? v.cast<Object?>() : const [];
DateTime? _dt(Object? v) => v is String ? DateTime.tryParse(v)?.toUtc() : null;
DateTime _dtReq(Object? v) =>
    _dt(v) ?? DateTime.fromMillisecondsSinceEpoch(0, isUtc: true);

/// A conversation: `(tenantId, kind, subjectId)`.
class ConversationRef {
  const ConversationRef({
    required this.tenantId,
    required this.kind,
    required this.subjectId,
  });

  final String tenantId;
  final String kind;
  final String subjectId;

  String get key => '$tenantId/$kind/$subjectId';

  @override
  bool operator ==(Object other) =>
      other is ConversationRef &&
      other.tenantId == tenantId &&
      other.kind == kind &&
      other.subjectId == subjectId;

  @override
  int get hashCode => Object.hash(tenantId, kind, subjectId);

  @override
  String toString() => 'ConversationRef($key)';
}

class ChatSender {
  const ChatSender({this.userId, required this.name, this.deleted = false});

  /// Null when the account was deleted.
  final String? userId;
  final String name;
  final bool deleted;

  factory ChatSender.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return ChatSender(
      userId: _s(m['user_id']),
      name: _s(m['name']) ?? '',
      deleted: _b(m['deleted']),
    );
  }

  Map<String, Object?> toJson() =>
      {'user_id': userId, 'name': name, 'deleted': deleted};

  ChatSender asDeleted(String? newName) =>
      ChatSender(userId: null, name: newName ?? name, deleted: true);

  @override
  bool operator ==(Object other) =>
      other is ChatSender &&
      other.userId == userId &&
      other.name == name &&
      other.deleted == deleted;

  @override
  int get hashCode => Object.hash(userId, name, deleted);
}

/// A stored mention. Offsets are in Unicode code points of the stored body.
class Mention {
  const Mention({this.userId, required this.offset, required this.length});

  final String? userId;
  final int offset;
  final int length;

  factory Mention.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return Mention(
      userId: _s(m['user_id']),
      offset: _i(m['offset']),
      length: _i(m['length']),
    );
  }

  Map<String, Object?> toJson() =>
      {'user_id': userId, 'offset': offset, 'length': length};

  Mention withoutUser() => Mention(offset: offset, length: length);

  @override
  bool operator ==(Object other) =>
      other is Mention &&
      other.userId == userId &&
      other.offset == offset &&
      other.length == length;

  @override
  int get hashCode => Object.hash(userId, offset, length);
}

enum ReplyState {
  visible,
  deleted,
  hidden,

  /// A state this client does not know; shown like [hidden].
  unknown;

  static ReplyState parse(Object? v) => switch (v) {
        'visible' => visible,
        'deleted' => deleted,
        'hidden' => hidden,
        _ => unknown,
      };
}

class ReplyPreview {
  const ReplyPreview({
    required this.messageId,
    required this.seq,
    required this.state,
    this.sender,
    this.excerpt,
  });

  final String messageId;
  final int seq;
  final ReplyState state;
  final ChatSender? sender;
  final String? excerpt;

  factory ReplyPreview.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    final state = ReplyState.parse(m['state']);
    return ReplyPreview(
      messageId: _s(m['message_id']) ?? '',
      seq: _i(m['seq']),
      state: state,
      sender: m['sender'] == null ? null : ChatSender.fromJson(m['sender']),
      excerpt: state == ReplyState.visible ? _s(m['excerpt']) : null,
    );
  }

  Map<String, Object?> toJson() => {
        'message_id': messageId,
        'seq': seq,
        'state': state.name,
        'sender': sender?.toJson(),
        'excerpt': excerpt,
      };

  /// The preview the target's current state implies.
  factory ReplyPreview.of(ChatMessage target) => ReplyPreview(
        messageId: target.id,
        seq: target.seq,
        state: target.isTombstone ? ReplyState.deleted : ReplyState.visible,
        sender: target.sender,
        excerpt: target.isTombstone || target.body == null
            ? null
            : TextOffsets.take(target.body!, 120),
      );

  /// Shown and stored as deleted, no excerpt (sync rule 5).
  ReplyPreview asDeleted() => ReplyPreview(
      messageId: messageId, seq: seq, state: ReplyState.deleted, sender: sender);

  /// Shown and stored as hidden, no excerpt and no sender.
  ReplyPreview asHidden() =>
      ReplyPreview(messageId: messageId, seq: seq, state: ReplyState.hidden);

  ReplyPreview withSender(ChatSender? s) => ReplyPreview(
      messageId: messageId,
      seq: seq,
      state: state,
      sender: s,
      excerpt: excerpt);
}

class Reaction {
  const Reaction({
    required this.reaction,
    required this.count,
    this.userIds = const [],
  });

  final String reaction;
  final int count;

  /// Without deleted accounts, so it can be shorter than [count].
  final List<String> userIds;

  factory Reaction.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return Reaction(
      reaction: _s(m['reaction']) ?? '',
      count: _i(m['count']),
      userIds: [for (final u in _l(m['user_ids'])) if (u is String) u],
    );
  }

  Map<String, Object?> toJson() =>
      {'reaction': reaction, 'count': count, 'user_ids': userIds};

  bool get isKnown => isKnownReaction(reaction);
}

class ChatMessage {
  const ChatMessage({
    required this.id,
    required this.seq,
    required this.rev,
    required this.clientMsgId,
    required this.sender,
    this.body,
    this.mentions = const [],
    this.replyTo,
    this.reactions = const [],
    required this.createdAt,
    this.editedAt,
    this.deletedAt,
    this.deletedBy,
  });

  final String id;
  final int seq;
  final int rev;
  final String clientMsgId;
  final ChatSender sender;

  /// Null exactly for a tombstone.
  final String? body;
  final List<Mention> mentions;
  final ReplyPreview? replyTo;
  final List<Reaction> reactions;
  final DateTime createdAt;
  final DateTime? editedAt;
  final DateTime? deletedAt;

  /// `self` or `moderator`.
  final String? deletedBy;

  bool get isTombstone => deletedAt != null;

  factory ChatMessage.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    final deletedAt = _dt(m['deleted_at']);
    return ChatMessage(
      id: _s(m['id']) ?? '',
      seq: _i(m['seq']),
      rev: _i(m['rev']),
      clientMsgId: _s(m['client_msg_id']) ?? '',
      sender: ChatSender.fromJson(m['sender']),
      // A tombstone never carries text, whatever the payload says.
      body: deletedAt != null ? null : _s(m['body']),
      mentions: deletedAt != null
          ? const []
          : [for (final x in _l(m['mentions'])) Mention.fromJson(x)],
      replyTo: deletedAt != null || m['reply_to'] == null
          ? null
          : ReplyPreview.fromJson(m['reply_to']),
      reactions: deletedAt != null
          ? const []
          : [for (final x in _l(m['reactions'])) Reaction.fromJson(x)],
      createdAt: _dtReq(m['created_at']),
      editedAt: _dt(m['edited_at']),
      deletedAt: deletedAt,
      deletedBy: _s(m['deleted_by']),
    );
  }

  Map<String, Object?> toJson() => {
        'id': id,
        'seq': seq,
        'rev': rev,
        'client_msg_id': clientMsgId,
        'sender': sender.toJson(),
        'body': body,
        'mentions': [for (final x in mentions) x.toJson()],
        'reply_to': replyTo?.toJson(),
        'reactions': [for (final x in reactions) x.toJson()],
        'attachment': null,
        'created_at': createdAt.toIso8601String(),
        'edited_at': editedAt?.toIso8601String(),
        'deleted_at': deletedAt?.toIso8601String(),
        'deleted_by': deletedBy,
      };

  ChatMessage copyWith({
    ChatSender? sender,
    List<Mention>? mentions,
    List<Reaction>? reactions,
    Object? replyTo = _keep,
  }) =>
      ChatMessage(
        id: id,
        seq: seq,
        rev: rev,
        clientMsgId: clientMsgId,
        sender: sender ?? this.sender,
        body: body,
        mentions: mentions ?? this.mentions,
        replyTo: identical(replyTo, _keep) ? this.replyTo : replyTo as ReplyPreview?,
        reactions: reactions ?? this.reactions,
        createdAt: createdAt,
        editedAt: editedAt,
        deletedAt: deletedAt,
        deletedBy: deletedBy,
      );

  /// Rewrites everything that names the deleted account [userId]
  /// (sender_deleted change item). [name] is null when the account sent
  /// nothing in this conversation.
  ChatMessage rewriteDeletedAccount(String userId, String? name) {
    var s = sender;
    if (name != null && sender.userId == userId) s = sender.asDeleted(name);
    var r = replyTo;
    if (r != null && name != null && r.sender?.userId == userId) {
      r = r.withSender(r.sender!.asDeleted(name));
    }
    return ChatMessage(
      id: id,
      seq: seq,
      rev: rev,
      clientMsgId: clientMsgId,
      sender: s,
      body: body,
      mentions: [
        for (final x in mentions) x.userId == userId ? x.withoutUser() : x
      ],
      replyTo: r,
      reactions: [
        for (final x in reactions)
          Reaction(
            reaction: x.reaction,
            count: x.count,
            userIds: [for (final u in x.userIds) if (u != userId) u],
          )
      ],
      createdAt: createdAt,
      editedAt: editedAt,
      deletedAt: deletedAt,
      deletedBy: deletedBy,
    );
  }
}

const Object _keep = Object();

class ChatPin {
  const ChatPin({
    required this.message,
    required this.pinnedAt,
    this.pinnedByUserId,
  });

  final ChatMessage message;
  final DateTime pinnedAt;
  final String? pinnedByUserId;

  static ChatPin? fromJson(Object? json) {
    final m = _m(json);
    if (m == null) return null;
    return ChatPin(
      message: ChatMessage.fromJson(m['message']),
      pinnedAt: _dtReq(m['pinned_at']),
      pinnedByUserId: _s(m['pinned_by_user_id']),
    );
  }

  Map<String, Object?> toJson() => {
        'message': message.toJson(),
        'pinned_at': pinnedAt.toIso8601String(),
        'pinned_by_user_id': pinnedByUserId,
      };

  ChatPin withMessage(ChatMessage m) => ChatPin(
      message: m, pinnedAt: pinnedAt, pinnedByUserId: pinnedByUserId);

  ChatPin withoutPinner() =>
      ChatPin(message: message, pinnedAt: pinnedAt, pinnedByUserId: null);
}

class ReadState {
  const ReadState({
    required this.myReadSeq,
    required this.othersReadSeq,
    required this.unread,
  });

  final int myReadSeq;
  final int othersReadSeq;
  final int unread;

  factory ReadState.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return ReadState(
      myReadSeq: _i(m['my_read_seq']),
      othersReadSeq: _i(m['others_read_seq']),
      unread: _i(m['unread']),
    );
  }
}

class ConversationState {
  const ConversationState({
    required this.kind,
    required this.subjectId,
    required this.rev,
    required this.lastSeq,
    required this.myReadSeq,
    required this.othersReadSeq,
    required this.unread,
    required this.canPost,
    required this.canModerate,
    this.readOnlyReason,
    this.pin,
  });

  final String kind;
  final String subjectId;
  final int rev;
  final int lastSeq;
  final int myReadSeq;
  final int othersReadSeq;
  final int unread;
  final bool canPost;
  final bool canModerate;

  /// `draft`, `cancelled` or null.
  final String? readOnlyReason;
  final ChatPin? pin;

  factory ConversationState.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return ConversationState(
      kind: _s(m['kind']) ?? '',
      subjectId: _s(m['subject_id']) ?? '',
      rev: _i(m['rev']),
      lastSeq: _i(m['last_seq']),
      myReadSeq: _i(m['my_read_seq']),
      othersReadSeq: _i(m['others_read_seq']),
      unread: _i(m['unread']),
      canPost: _b(m['can_post']),
      canModerate: _b(m['can_moderate']),
      readOnlyReason: _s(m['read_only_reason']),
      pin: ChatPin.fromJson(m['pin']),
    );
  }
}

class ConversationSummary {
  const ConversationSummary({
    required this.kind,
    required this.subjectId,
    required this.rev,
    required this.lastSeq,
    required this.unread,
    this.lastMessage,
  });

  final String kind;
  final String subjectId;
  final int rev;
  final int lastSeq;
  final int unread;
  final ChatMessage? lastMessage;

  factory ConversationSummary.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return ConversationSummary(
      kind: _s(m['kind']) ?? '',
      subjectId: _s(m['subject_id']) ?? '',
      rev: _i(m['rev']),
      lastSeq: _i(m['last_seq']),
      unread: _i(m['unread']),
      lastMessage: m['last_message'] == null
          ? null
          : ChatMessage.fromJson(m['last_message']),
    );
  }
}

class ChatMember {
  const ChatMember({
    required this.userId,
    required this.name,
    this.canPost = true,
  });

  final String userId;
  final String name;
  final bool canPost;

  factory ChatMember.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return ChatMember(
      userId: _s(m['user_id']) ?? '',
      name: _s(m['name']) ?? '',
      canPost: _b(m['can_post'], true),
    );
  }

  Map<String, Object?> toJson() =>
      {'user_id': userId, 'name': name, 'can_post': canPost};
}

class MessagePage {
  const MessagePage({
    required this.messages,
    required this.hasMore,
    required this.rev,
  });

  /// Ascending by `seq`.
  final List<ChatMessage> messages;
  final bool hasMore;
  final int rev;

  factory MessagePage.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return MessagePage(
      messages: [for (final x in _l(m['messages'])) ChatMessage.fromJson(x)],
      hasMore: _b(m['has_more']),
      rev: _i(m['rev']),
    );
  }
}

/// One item of `changes` or a `change` frame.
sealed class ChatChange {
  const ChatChange(this.rev);
  final int rev;

  /// Null for a null or malformed item.
  static ChatChange? fromJson(Object? json) {
    final m = _m(json);
    if (m == null) return null;
    final rev = _i(m['rev']);
    switch (m['type']) {
      case 'message':
        if (m['message'] == null) return UnknownChange(rev);
        return MessageChange(rev, ChatMessage.fromJson(m['message']));
      case 'hidden':
        return HiddenChange(rev, _s(m['message_id']) ?? '', _i(m['seq']));
      case 'pin':
        return PinChange(rev, ChatPin.fromJson(m['pin']));
      case 'sender_deleted':
        final id = _s(m['user_id']);
        if (id == null) return UnknownChange(rev);
        return SenderDeletedChange(rev, id, _s(m['name']));
      default:
        return UnknownChange(rev);
    }
  }
}

class MessageChange extends ChatChange {
  const MessageChange(super.rev, this.message);
  final ChatMessage message;
}

class HiddenChange extends ChatChange {
  const HiddenChange(super.rev, this.messageId, this.seq);
  final String messageId;
  final int seq;
}

class PinChange extends ChatChange {
  const PinChange(super.rev, this.pin);
  final ChatPin? pin;
}

class SenderDeletedChange extends ChatChange {
  const SenderDeletedChange(super.rev, this.userId, this.name);
  final String userId;
  final String? name;
}

/// An item of a type this client does not know: only advances the counter.
class UnknownChange extends ChatChange {
  const UnknownChange(super.rev);
}

class ChangePage {
  const ChangePage({
    required this.changes,
    required this.rev,
    required this.nextRev,
    required this.hasMore,
    required this.myReadSeq,
    required this.othersReadSeq,
  });

  final List<ChatChange> changes;
  final int rev;
  final int nextRev;
  final bool hasMore;
  final int myReadSeq;
  final int othersReadSeq;

  factory ChangePage.fromJson(Object? json) {
    final m = _m(json) ?? const {};
    return ChangePage(
      changes: [
        for (final x in _l(m['changes'])) ?ChatChange.fromJson(x),
      ],
      rev: _i(m['rev']),
      nextRev: _i(m['next_rev']),
      hasMore: _b(m['has_more']),
      myReadSeq: _i(m['my_read_seq']),
      othersReadSeq: _i(m['others_read_seq']),
    );
  }
}

/// A mention in a request: offsets in code points of the body as sent.
class MentionInput {
  const MentionInput({
    required this.userId,
    required this.offset,
    required this.length,
  });
  final String userId;
  final int offset;
  final int length;

  Map<String, Object?> toJson() =>
      {'user_id': userId, 'offset': offset, 'length': length};
}

class OutgoingMessage {
  const OutgoingMessage({
    required this.clientMsgId,
    required this.body,
    this.replyToId,
    this.mentions = const [],
  });

  final String clientMsgId;
  final String body;
  final String? replyToId;
  final List<MentionInput> mentions;

  Map<String, Object?> toJson() => {
        'client_msg_id': clientMsgId,
        'body': body,
        'reply_to_id': replyToId,
        'mentions': [for (final m in mentions) m.toJson()],
      };
}

/// Head of a conversation as announced by `ack` and `ping`.
class ConversationHead {
  const ConversationHead({
    required this.rev,
    required this.myReadSeq,
    required this.othersReadSeq,
    required this.canPost,
    required this.canModerate,
    this.readOnlyReason,
  });

  final int rev;
  final int myReadSeq;
  final int othersReadSeq;
  final bool canPost;
  final bool canModerate;
  final String? readOnlyReason;

  factory ConversationHead.fromJson(Map<String, Object?> m) => ConversationHead(
        rev: _i(m['rev']),
        myReadSeq: _i(m['my_read_seq']),
        othersReadSeq: _i(m['others_read_seq']),
        canPost: _b(m['can_post']),
        canModerate: _b(m['can_moderate']),
        readOnlyReason: _s(m['read_only_reason']),
      );
}

/// Parses `{"error": "<code>"}` bodies for transport implementations.
ChatErrorCode parseErrorBody(Object? body) =>
    ChatErrorCode.parse(_m(body)?['error']);
