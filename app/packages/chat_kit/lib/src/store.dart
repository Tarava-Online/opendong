import 'errors.dart';
import 'models.dart';

/// Cached facts of one conversation other than messages.
class ConversationMeta {
  const ConversationMeta({
    this.syncedRev = 0,
    this.pinRev = 0,
    this.myReadSeq = 0,
    this.othersReadSeq = 0,
    this.lastSeq = 0,
    this.unread = 0,
    this.canPost = false,
    this.canModerate = false,
    this.readOnlyReason,
    this.pin,
    this.members = const [],
    this.hasMoreHistory = false,
  });

  final int syncedRev;
  final int pinRev;
  final int myReadSeq;
  final int othersReadSeq;
  final int lastSeq;
  final int unread;
  final bool canPost;
  final bool canModerate;
  final String? readOnlyReason;
  final ChatPin? pin;
  final List<ChatMember> members;
  final bool hasMoreHistory;

  Map<String, Object?> toJson() => {
        'synced_rev': syncedRev,
        'pin_rev': pinRev,
        'my_read_seq': myReadSeq,
        'others_read_seq': othersReadSeq,
        'last_seq': lastSeq,
        'unread': unread,
        'can_post': canPost,
        'can_moderate': canModerate,
        'read_only_reason': readOnlyReason,
        'pin': pin?.toJson(),
        'members': [for (final m in members) m.toJson()],
        'has_more_history': hasMoreHistory,
      };

  factory ConversationMeta.fromJson(Map<String, Object?> m) {
    int i(String k) => (m[k] as num?)?.toInt() ?? 0;
    return ConversationMeta(
      syncedRev: i('synced_rev'),
      pinRev: i('pin_rev'),
      myReadSeq: i('my_read_seq'),
      othersReadSeq: i('others_read_seq'),
      lastSeq: i('last_seq'),
      unread: i('unread'),
      canPost: m['can_post'] == true,
      canModerate: m['can_moderate'] == true,
      readOnlyReason: m['read_only_reason'] as String?,
      pin: ChatPin.fromJson(m['pin']),
      members: [
        for (final x in (m['members'] as List? ?? const []))
          ChatMember.fromJson(x)
      ],
      hasMoreHistory: m['has_more_history'] == true,
    );
  }
}

enum OutboxStatus { pending, failed }

/// A message not yet accepted by the server. Persisted before the first
/// attempt, removed when the server's copy arrives or the user discards it.
class OutboxEntry {
  const OutboxEntry({
    required this.clientMsgId,
    required this.body,
    this.replyToId,
    this.mentions = const [],
    required this.createdAt,
    this.status = OutboxStatus.pending,
    this.attempts = 0,
    this.failureCode,
  });

  final String clientMsgId;
  final String body;
  final String? replyToId;
  final List<MentionInput> mentions;
  final DateTime createdAt;
  final OutboxStatus status;
  final int attempts;
  final ChatErrorCode? failureCode;

  OutgoingMessage toOutgoing() => OutgoingMessage(
      clientMsgId: clientMsgId,
      body: body,
      replyToId: replyToId,
      mentions: mentions);

  OutboxEntry copyWith({
    OutboxStatus? status,
    int? attempts,
    ChatErrorCode? failureCode,
    bool clearFailure = false,
  }) =>
      OutboxEntry(
        clientMsgId: clientMsgId,
        body: body,
        replyToId: replyToId,
        mentions: mentions,
        createdAt: createdAt,
        status: status ?? this.status,
        attempts: attempts ?? this.attempts,
        failureCode: clearFailure ? null : failureCode ?? this.failureCode,
      );

  Map<String, Object?> toJson() => {
        'client_msg_id': clientMsgId,
        'body': body,
        'reply_to_id': replyToId,
        'mentions': [for (final m in mentions) m.toJson()],
        'created_at': createdAt.toIso8601String(),
        'status': status.name,
        'attempts': attempts,
        'failure_code': failureCode?.wire,
      };
}

/// Rewrite for a `sender_deleted` item.
class DeletedAccountRewrite {
  const DeletedAccountRewrite(this.userId, this.name);
  final String userId;
  final String? name;
}

/// Everything one unit of work changes. A store applies it atomically (a SQL
/// store: one transaction).
class ChatStoreBatch {
  ConversationMeta? meta;

  /// Inserted, or replaced only when `rev` is higher than the stored one.
  final List<ChatMessage> putMessages = [];
  final List<String> removeMessageIds = [];

  /// Replaces the preview in every cached reply to the key, unless the id is a
  /// known tombstone or hidden id.
  final Map<String, ReplyPreview> replyPreviewUpdates = {};
  final List<DeletedAccountRewrite> deletedAccounts = [];
  final Set<String> addTombstoneIds = {};
  final Set<String> addHiddenIds = {};
  final List<OutboxEntry> putOutbox = [];
  final List<String> removeOutbox = [];

  bool get isEmpty =>
      meta == null &&
      putMessages.isEmpty &&
      removeMessageIds.isEmpty &&
      replyPreviewUpdates.isEmpty &&
      deletedAccounts.isEmpty &&
      addTombstoneIds.isEmpty &&
      addHiddenIds.isEmpty &&
      putOutbox.isEmpty &&
      removeOutbox.isEmpty;
}

/// Persisted cache and outbox, per conversation.
///
/// Invariants every implementation MUST keep (see `chatStoreContractTests`):
/// - a message is replaced only by one with a higher `rev`;
/// - when a tombstone is put, or an id is added to the hidden ids: the message
///   row holds no body, mentions or reactions; every cached reply preview that
///   quotes it becomes `deleted` / `hidden` without excerpt; a pin of it is
///   dropped; the id joins the tombstone / hidden ids; no text of it is left
///   anywhere (SQL: secure delete, no index over bodies);
/// - a message whose id is in the hidden ids is never stored again;
/// - [reset] keeps the outbox and the tombstone / hidden ids; the cache of
///   one conversation goes, so does everything else only in
///   [wipeConversation].
abstract class ChatStore {
  Future<ConversationMeta?> meta(ConversationRef ref);

  /// The newest [limit] messages with `seq` below [beforeSeq] (all if null),
  /// ascending by `seq`.
  Future<List<ChatMessage>> messages(ConversationRef ref,
      {int? beforeSeq, required int limit});
  Future<Set<String>> tombstoneIds(ConversationRef ref);
  Future<Set<String>> hiddenIds(ConversationRef ref);

  /// In order of creation.
  Future<List<OutboxEntry>> outbox(ConversationRef ref);
  Future<List<ConversationRef>> conversationsWithOutbox();

  Future<void> apply(ConversationRef ref, ChatStoreBatch batch);

  /// Drops messages, pin, members and revs; keeps outbox and ids.
  Future<void> reset(ConversationRef ref);

  /// Drops everything of one conversation, outbox and ids included.
  Future<void> wipeConversation(ConversationRef ref);

  /// Logout, revocation, account deletion.
  Future<void> wipeAll();
}

class _Conv {
  ConversationMeta? meta;
  final Map<String, ChatMessage> messages = {};
  final Set<String> tombstones = {};
  final Set<String> hidden = {};
  final List<OutboxEntry> outbox = [];
}

/// In-memory [ChatStore] for tests and as the reference implementation.
class MemoryChatStore implements ChatStore {
  final Map<String, _Conv> _convs = {};

  _Conv _c(ConversationRef ref) => _convs.putIfAbsent(ref.key, _Conv.new);

  /// For tests: every string the store still holds for [ref] (messages, pin,
  /// previews, outbox), to prove that no deleted text survives.
  String debugDump(ConversationRef ref) {
    final c = _c(ref);
    final b = StringBuffer();
    for (final m in c.messages.values) {
      b.writeln(m.toJson());
    }
    b.writeln(c.meta?.toJson());
    for (final o in c.outbox) {
      b.writeln(o.toJson());
    }
    return b.toString();
  }

  @override
  Future<ConversationMeta?> meta(ConversationRef ref) async => _c(ref).meta;

  @override
  Future<List<ChatMessage>> messages(ConversationRef ref,
      {int? beforeSeq, required int limit}) async {
    final all = _c(ref)
        .messages
        .values
        .where((m) => beforeSeq == null || m.seq < beforeSeq)
        .toList()
      ..sort((a, b) => a.seq.compareTo(b.seq));
    return all.length <= limit ? all : all.sublist(all.length - limit);
  }

  @override
  Future<Set<String>> tombstoneIds(ConversationRef ref) async =>
      {..._c(ref).tombstones};

  @override
  Future<Set<String>> hiddenIds(ConversationRef ref) async => {..._c(ref).hidden};

  @override
  Future<List<OutboxEntry>> outbox(ConversationRef ref) async =>
      [..._c(ref).outbox];

  @override
  Future<List<ConversationRef>> conversationsWithOutbox() async {
    final out = <ConversationRef>[];
    for (final e in _convs.entries) {
      if (e.value.outbox.isEmpty) continue;
      final p = e.key.split('/');
      out.add(ConversationRef(tenantId: p[0], kind: p[1], subjectId: p[2]));
    }
    return out;
  }

  void _scrub(_Conv c, String id, {required bool hidden}) {
    c.messages.remove(id);
    for (final e in c.messages.entries.toList()) {
      final r = e.value.replyTo;
      if (r != null && r.messageId == id) {
        c.messages[e.key] = e.value
            .copyWith(replyTo: hidden ? r.asHidden() : r.asDeleted());
      }
    }
    final pin = c.meta?.pin;
    if (pin != null && pin.message.id == id) {
      c.meta = _withPin(c.meta!, null);
    }
  }

  ConversationMeta _withPin(ConversationMeta m, ChatPin? pin) => ConversationMeta(
        syncedRev: m.syncedRev,
        pinRev: m.pinRev,
        myReadSeq: m.myReadSeq,
        othersReadSeq: m.othersReadSeq,
        lastSeq: m.lastSeq,
        unread: m.unread,
        canPost: m.canPost,
        canModerate: m.canModerate,
        readOnlyReason: m.readOnlyReason,
        pin: pin,
        members: m.members,
        hasMoreHistory: m.hasMoreHistory,
      );

  @override
  Future<void> apply(ConversationRef ref, ChatStoreBatch b) async {
    final c = _c(ref);
    if (b.meta != null) c.meta = b.meta;
    for (final m in b.putMessages) {
      if (c.hidden.contains(m.id) || b.addHiddenIds.contains(m.id)) continue;
      // A live copy of an id known as tombstone is stale: never stored again.
      if (c.tombstones.contains(m.id) && !m.isTombstone) continue;
      final old = c.messages[m.id];
      if (old != null && m.rev <= old.rev) continue;
      c.messages[m.id] = m;
      if (m.isTombstone) c.tombstones.add(m.id);
    }
    for (final id in b.addTombstoneIds) {
      c.tombstones.add(id);
    }
    // Tombstones: scrub quoting previews and the pin.
    for (final id in c.tombstones) {
      final stored = c.messages[id];
      if (stored != null && !stored.isTombstone) continue;
      _scrubQuotes(c, id, hidden: false);
    }
    for (final id in b.removeMessageIds) {
      c.messages.remove(id);
    }
    for (final id in b.addHiddenIds) {
      c.hidden.add(id);
      _scrub(c, id, hidden: true);
    }
    for (final e in b.replyPreviewUpdates.entries) {
      if (c.tombstones.contains(e.key) || c.hidden.contains(e.key)) continue;
      for (final m in c.messages.entries.toList()) {
        if (m.value.replyTo?.messageId == e.key) {
          c.messages[m.key] = m.value.copyWith(replyTo: e.value);
        }
      }
    }
    for (final d in b.deletedAccounts) {
      for (final e in c.messages.entries.toList()) {
        c.messages[e.key] = e.value.rewriteDeletedAccount(d.userId, d.name);
      }
      final meta = c.meta;
      if (meta != null) {
        final pin = meta.pin;
        ChatPin? newPin = pin;
        if (pin != null) {
          newPin = pin
              .withMessage(pin.message.rewriteDeletedAccount(d.userId, d.name));
          if (pin.pinnedByUserId == d.userId) newPin = newPin.withoutPinner();
        }
        c.meta = ConversationMeta(
          syncedRev: meta.syncedRev,
          pinRev: meta.pinRev,
          myReadSeq: meta.myReadSeq,
          othersReadSeq: meta.othersReadSeq,
          lastSeq: meta.lastSeq,
          unread: meta.unread,
          canPost: meta.canPost,
          canModerate: meta.canModerate,
          readOnlyReason: meta.readOnlyReason,
          pin: newPin,
          members: [
            for (final m in meta.members)
              if (m.userId != d.userId) m
          ],
          hasMoreHistory: meta.hasMoreHistory,
        );
      }
    }
    for (final o in b.putOutbox) {
      final i = c.outbox.indexWhere((x) => x.clientMsgId == o.clientMsgId);
      if (i >= 0) {
        c.outbox[i] = o;
      } else {
        c.outbox.add(o);
      }
    }
    for (final id in b.removeOutbox) {
      c.outbox.removeWhere((x) => x.clientMsgId == id);
    }
  }

  void _scrubQuotes(_Conv c, String id, {required bool hidden}) {
    for (final e in c.messages.entries.toList()) {
      final r = e.value.replyTo;
      if (r != null &&
          r.messageId == id &&
          r.state != ReplyState.deleted &&
          r.state != ReplyState.hidden) {
        c.messages[e.key] = e.value.copyWith(replyTo: r.asDeleted());
      }
    }
    final pin = c.meta?.pin;
    if (pin != null && pin.message.id == id) c.meta = _withPin(c.meta!, null);
  }

  @override
  Future<void> reset(ConversationRef ref) async {
    final c = _c(ref);
    c.meta = null;
    c.messages.clear();
  }

  @override
  Future<void> wipeConversation(ConversationRef ref) async {
    _convs.remove(ref.key);
  }

  @override
  Future<void> wipeAll() async => _convs.clear();
}
