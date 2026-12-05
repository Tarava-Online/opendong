import 'package:chat_kit/chat_kit.dart';

const chatGroupId = 'g1';
const chatEventId = 'e1';

/// The conversation of event `e1` of group `g1`.
const chatRef = ConversationRef(
  tenantId: chatGroupId,
  kind: 'event',
  subjectId: chatEventId,
);

/// The id of the signed-in test user (`meJson`).
const chatMeId = '0b9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d11';

Map<String, Object?> chatSenderJson({
  String? id = 'u2',
  String name = 'سارا',
  bool deleted = false,
}) => {'user_id': id, 'name': name, 'deleted': deleted};

Map<String, Object?> chatMessageJson({
  String id = 'm1',
  int seq = 1,
  int rev = 1,
  String clientMsgId = 'c1',
  Map<String, Object?>? sender,
  String? body = 'سلام',
  Object? replyTo,
  bool deleted = false,
  String? deletedBy,
  List<Object?> mentions = const [],
}) => {
  'id': id,
  'seq': seq,
  'rev': rev,
  'client_msg_id': clientMsgId,
  'sender': sender ?? chatSenderJson(),
  'body': deleted ? null : body,
  'mentions': deleted ? <Object?>[] : mentions,
  'reply_to': deleted ? null : replyTo,
  'reactions': <Object?>[],
  'attachment': null,
  'created_at': '2026-12-05T10:00:00Z',
  'edited_at': null,
  'deleted_at': deleted ? '2026-12-05T10:05:00Z' : null,
  'deleted_by': deleted ? deletedBy ?? 'self' : null,
};

Map<String, Object?> chatStateJson({
  bool canPost = true,
  bool canModerate = false,
  String? readOnlyReason,
  int rev = 1,
  int lastSeq = 1,
  int myReadSeq = 0,
  Object? pin,
}) => {
  'kind': 'event',
  'subject_id': chatEventId,
  'rev': rev,
  'last_seq': lastSeq,
  'my_read_seq': myReadSeq,
  'others_read_seq': 0,
  'unread': 0,
  'can_post': canPost,
  'can_moderate': canModerate,
  'read_only_reason': readOnlyReason,
  'pin': pin,
};

Map<String, Object?> chatPageJson(
  List<Map<String, Object?>> messages, {
  bool hasMore = false,
  int rev = 1,
}) => {'messages': messages, 'has_more': hasMore, 'rev': rev};

Map<String, Object?> chatChangesJson({int rev = 1}) => {
  'changes': <Object?>[],
  'rev': rev,
  'next_rev': rev,
  'has_more': false,
  'my_read_seq': 0,
  'others_read_seq': 0,
};

List<Map<String, Object?>> chatMembersJson() => [
  {'user_id': chatMeId, 'name': 'علی', 'can_post': true},
  {'user_id': 'u2', 'name': 'سارا', 'can_post': true},
];
