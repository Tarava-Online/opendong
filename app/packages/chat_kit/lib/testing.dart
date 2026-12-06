/// Test support for hosts: a controllable clock and the contract suite every
/// [ChatStore] must pass. Import in tests only.
library;

import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'chat_kit.dart';

/// A [ChatClock] whose time and timers are driven by [advance].
class FakeChatClock implements ChatClock {
  FakeChatClock([DateTime? start])
      : _now = start ?? DateTime.utc(2026, 12, 4, 12);

  DateTime _now;
  final List<_FakeTimer> _timers = [];

  @override
  DateTime now() => _now;

  @override
  Timer timer(Duration d, void Function() f) {
    final t = _FakeTimer(_now.add(d), f);
    _timers.add(t);
    return t;
  }

  int get pendingTimers => _timers.where((t) => t.isActive).length;

  /// Moves time forward, firing due timers in order.
  void advance(Duration d) {
    final target = _now.add(d);
    while (true) {
      final due = _timers.where((t) => t.isActive && !t.at.isAfter(target)).toList()
        ..sort((a, b) => a.at.compareTo(b.at));
      if (due.isEmpty) break;
      final t = due.first;
      if (t.at.isAfter(_now)) _now = t.at;
      t.fire();
    }
    _now = target;
    _timers.removeWhere((t) => !t.isActive);
  }
}

class _FakeTimer implements Timer {
  _FakeTimer(this.at, this._f);
  final DateTime at;
  final void Function() _f;
  bool _active = true;

  void fire() {
    if (!_active) return;
    _active = false;
    _f();
  }

  @override
  void cancel() => _active = false;

  @override
  bool get isActive => _active;

  @override
  int get tick => 0;
}

const _marker = 'SECRET-MARKER-TEXT';

ChatMessage _msg(
  String id,
  int seq,
  int rev, {
  String? body = 'hello',
  String senderId = 'u1',
  String senderName = 'Sara',
  ReplyPreview? replyTo,
  List<Mention> mentions = const [],
  List<Reaction> reactions = const [],
  bool tombstone = false,
}) =>
    ChatMessage(
      id: id,
      seq: seq,
      rev: rev,
      clientMsgId: 'c-$id',
      sender: ChatSender(userId: senderId, name: senderName),
      body: tombstone ? null : body,
      mentions: tombstone ? const [] : mentions,
      replyTo: tombstone ? null : replyTo,
      reactions: tombstone ? const [] : reactions,
      createdAt: DateTime.utc(2026, 12, 4, 10, seq),
      deletedAt: tombstone ? DateTime.utc(2026, 12, 4, 11) : null,
      deletedBy: tombstone ? 'self' : null,
    );

/// Runs the store contract. [create] makes an empty store; [reopen] (optional)
/// returns a store over the same data after a restart (a SQL store reopens its
/// file); the default is the same instance.
void chatStoreContractTests(
  Future<ChatStore> Function() create, {
  Future<ChatStore> Function(ChatStore previous)? reopen,
}) {
  const ref = ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 's1');
  const other = ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 's2');

  Future<ChatStore> reload(ChatStore s) async =>
      reopen == null ? s : await reopen(s);

  group('ChatStore contract', () {
    late ChatStore store;
    setUp(() async => store = await create());

    test('messages come back by seq, with beforeSeq and limit', () async {
      final b = ChatStoreBatch()
        ..putMessages.addAll([_msg('c', 3, 3), _msg('a', 1, 1), _msg('b', 2, 2)]);
      await store.apply(ref, b);
      final all = await store.messages(ref, limit: 10);
      expect(all.map((m) => m.id), ['a', 'b', 'c']);
      final newest2 = await store.messages(ref, limit: 2);
      expect(newest2.map((m) => m.id), ['b', 'c']);
      final before = await store.messages(ref, beforeSeq: 3, limit: 1);
      expect(before.map((m) => m.id), ['b']);
      expect(await store.messages(other, limit: 10), isEmpty);
    });

    test('a message is replaced only by a higher rev', () async {
      await store.apply(ref, ChatStoreBatch()..putMessages.add(_msg('a', 1, 5, body: 'v5')));
      await store.apply(ref, ChatStoreBatch()..putMessages.add(_msg('a', 1, 4, body: 'v4')));
      await store.apply(ref, ChatStoreBatch()..putMessages.add(_msg('a', 1, 5, body: 'same')));
      expect((await store.messages(ref, limit: 5)).single.body, 'v5');
      await store.apply(ref, ChatStoreBatch()..putMessages.add(_msg('a', 1, 6, body: 'v6')));
      expect((await store.messages(ref, limit: 5)).single.body, 'v6');
    });

    test('meta and pin survive a reload', () async {
      final pin = ChatPin(
          message: _msg('a', 1, 1), pinnedAt: DateTime.utc(2026), pinnedByUserId: 'u2');
      final b = ChatStoreBatch()
        ..putMessages.add(_msg('a', 1, 1))
        ..meta = ConversationMeta(
            syncedRev: 7, pinRev: 6, myReadSeq: 1, othersReadSeq: 1, lastSeq: 1,
            pin: pin, members: const [ChatMember(userId: 'u1', name: 'Sara')]);
      await store.apply(ref, b);
      store = await reload(store);
      final meta = (await store.meta(ref))!;
      expect(meta.syncedRev, 7);
      expect(meta.pinRev, 6);
      expect(meta.pin!.message.id, 'a');
      expect(meta.pin!.pinnedByUserId, 'u2');
      expect(meta.members.single.name, 'Sara');
    });

    test('tombstone and hidden ids survive a reload', () async {
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.addAll([_msg('a', 1, 1), _msg('b', 2, 2)])
            ..putMessages.add(_msg('a', 1, 3, tombstone: true))
            ..addHiddenIds.add('b'));
      store = await reload(store);
      expect(await store.tombstoneIds(ref), {'a'});
      expect(await store.hiddenIds(ref), {'b'});
    });

    test('outbox persists in order and can be updated and removed', () async {
      OutboxEntry e(String id) => OutboxEntry(
          clientMsgId: id, body: 'text $id', createdAt: DateTime.utc(2026),
          mentions: const [MentionInput(userId: 'u2', offset: 0, length: 3)]);
      await store.apply(ref, ChatStoreBatch()..putOutbox.addAll([e('1'), e('2')]));
      store = await reload(store);
      var out = await store.outbox(ref);
      expect(out.map((x) => x.clientMsgId), ['1', '2']);
      expect(out.first.mentions.single.userId, 'u2');
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putOutbox.add(e('1').copyWith(status: OutboxStatus.failed, attempts: 2,
                failureCode: ChatErrorCode.invalidMessage))
            ..removeOutbox.add('2'));
      out = await store.outbox(ref);
      expect(out.single.status, OutboxStatus.failed);
      expect(out.single.attempts, 2);
      expect(out.single.failureCode, ChatErrorCode.invalidMessage);
      expect(await store.conversationsWithOutbox(), [ref]);
    });

    test('a tombstone purges the body, reply previews and the pin', () async {
      final quoted = _msg('q', 1, 1, body: _marker, mentions: const [
        Mention(userId: 'u2', offset: 0, length: 3)
      ], reactions: const [Reaction(reaction: 'heart', count: 1, userIds: ['u2'])]);
      final reply = _msg('r', 2, 2,
          replyTo: ReplyPreview(
              messageId: 'q', seq: 1, state: ReplyState.visible,
              sender: quoted.sender, excerpt: _marker));
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.addAll([quoted, reply])
            ..meta = ConversationMeta(
                pin: ChatPin(message: quoted, pinnedAt: DateTime.utc(2026))));
      await store.apply(
          ref, ChatStoreBatch()..putMessages.add(_msg('q', 1, 3, tombstone: true)));
      final msgs = await store.messages(ref, limit: 10);
      final q = msgs.firstWhere((m) => m.id == 'q');
      expect(q.body, isNull);
      expect(q.mentions, isEmpty);
      expect(q.reactions, isEmpty);
      final r = msgs.firstWhere((m) => m.id == 'r');
      expect(r.replyTo!.state, ReplyState.deleted);
      expect(r.replyTo!.excerpt, isNull);
      expect((await store.meta(ref))!.pin, isNull);
      final dump = [
        for (final m in msgs) m.toJson().toString(),
        (await store.meta(ref))!.toJson().toString(),
      ].join();
      expect(dump.contains(_marker), isFalse);
      expect(await store.tombstoneIds(ref), contains('q'));
    });

    test('a late reply preview update never revives a tombstone', () async {
      final reply = _msg('r', 2, 2,
          replyTo: const ReplyPreview(
              messageId: 'q', seq: 1, state: ReplyState.visible, excerpt: 'x'));
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.addAll([reply, _msg('q', 1, 3, tombstone: true)]));
      await store.apply(
          ref,
          ChatStoreBatch()
            ..replyPreviewUpdates['q'] = const ReplyPreview(
                messageId: 'q', seq: 1, state: ReplyState.visible, excerpt: _marker));
      final r = (await store.messages(ref, limit: 5)).firstWhere((m) => m.id == 'r');
      expect(r.replyTo!.state, ReplyState.deleted);
      expect(r.replyTo!.excerpt, isNull);
    });

    test('a live copy of a tombstoned id is dropped, whatever its rev',
        () async {
      // Known from a stored tombstone message.
      await store.apply(
          ref, ChatStoreBatch()..putMessages.add(_msg('q', 1, 3, tombstone: true)));
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.add(_msg('q', 1, 9, body: _marker)));
      var q = (await store.messages(ref, limit: 5)).single;
      expect(q.isTombstone, isTrue);
      expect(q.body, isNull);

      // Known only from the id set (the delete arrived as an id).
      await store.apply(ref, ChatStoreBatch()..addTombstoneIds.add('w'));
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.add(_msg('w', 2, 4, body: _marker)));
      final all = await store.messages(ref, limit: 5);
      expect(all.map((m) => m.id), ['q']);
      expect(await store.tombstoneIds(ref), {'q', 'w'});
      q = (await reload(store).then((s) => s.messages(ref, limit: 5))).single;
      expect(q.body, isNull);
    });

    test('hiding removes the message, hides previews and the pin, and sticks',
        () async {
      final target = _msg('h', 1, 1, body: _marker);
      final reply = _msg('r', 2, 2,
          replyTo: ReplyPreview(
              messageId: 'h', seq: 1, state: ReplyState.visible,
              sender: target.sender, excerpt: _marker));
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.addAll([target, reply])
            ..meta = ConversationMeta(
                pin: ChatPin(message: target, pinnedAt: DateTime.utc(2026))));
      await store.apply(ref, ChatStoreBatch()..addHiddenIds.add('h'));
      var msgs = await store.messages(ref, limit: 10);
      expect(msgs.map((m) => m.id), ['r']);
      expect(msgs.single.replyTo!.state, ReplyState.hidden);
      expect(msgs.single.replyTo!.excerpt, isNull);
      expect(msgs.single.replyTo!.sender, isNull);
      expect((await store.meta(ref))!.pin, isNull);
      // A stale copy cannot come back.
      await store.apply(ref, ChatStoreBatch()..putMessages.add(_msg('h', 1, 9)));
      msgs = await store.messages(ref, limit: 10);
      expect(msgs.map((m) => m.id), ['r']);
    });

    test('sender_deleted rewrites cached values', () async {
      final m = _msg('a', 1, 1, senderId: 'gone', senderName: 'Reza', mentions: const [
        Mention(userId: 'gone', offset: 0, length: 3)
      ], reactions: const [
        Reaction(reaction: 'fire', count: 2, userIds: ['gone', 'u2'])
      ]);
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.add(m)
            ..meta = const ConversationMeta(
                members: [ChatMember(userId: 'gone', name: 'Reza'), ChatMember(userId: 'u2', name: 'Ali')]));
      await store.apply(
          ref, ChatStoreBatch()..deletedAccounts.add(const DeletedAccountRewrite('gone', 'Reza')));
      final got = (await store.messages(ref, limit: 5)).single;
      expect(got.sender.deleted, isTrue);
      expect(got.sender.userId, isNull);
      expect(got.mentions.single.userId, isNull);
      expect(got.reactions.single.userIds, ['u2']);
      expect(got.reactions.single.count, 2);
      expect((await store.meta(ref))!.members.map((x) => x.userId), ['u2']);
    });

    test('reset drops the cache but keeps the outbox and the ids', () async {
      await store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.addAll([_msg('a', 1, 1), _msg('b', 2, 2, tombstone: true)])
            ..meta = const ConversationMeta(syncedRev: 4)
            ..addHiddenIds.add('z')
            ..putOutbox.add(OutboxEntry(
                clientMsgId: 'o', body: 'queued', createdAt: DateTime.utc(2026))));
      await store.reset(ref);
      expect(await store.messages(ref, limit: 10), isEmpty);
      expect(await store.meta(ref), isNull);
      expect((await store.outbox(ref)).single.clientMsgId, 'o');
      expect(await store.tombstoneIds(ref), {'b'});
      expect(await store.hiddenIds(ref), {'z'});
    });

    test('wipeConversation drops everything of one conversation only', () async {
      OutboxEntry o() =>
          OutboxEntry(clientMsgId: 'o', body: 'queued', createdAt: DateTime.utc(2026));
      for (final r in [ref, other]) {
        await store.apply(
            r,
            ChatStoreBatch()
              ..putMessages.add(_msg('a', 1, 1))
              ..addHiddenIds.add('z')
              ..putOutbox.add(o()));
      }
      await store.wipeConversation(ref);
      expect(await store.messages(ref, limit: 5), isEmpty);
      expect(await store.outbox(ref), isEmpty);
      expect(await store.hiddenIds(ref), isEmpty);
      expect((await store.outbox(other)).length, 1);
      expect((await store.messages(other, limit: 5)).length, 1);
      await store.wipeAll();
      expect(await store.outbox(other), isEmpty);
      expect(await store.conversationsWithOutbox(), isEmpty);
    });
  });
}
