import 'package:chat_kit/chat_kit.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';
import 'support/harness.dart';

const secret = 'SECRET-TEXT-OF-A-DELETED-MESSAGE';

void main() {
  group('rule 2: first load', () {
    test('synced_rev is min(state.rev, page.rev); a pin that changes between the '
        'two reads is caught up', () async {
      final h = Harness();
      final a = msg('a', 1, 3);
      final b = msg('b', 2, 12);
      h.transport.onState = () async => state(rev: 10, lastSeq: 2, pin: pinOf(a));
      h.transport.onMessages = (_, _) async =>
          MessagePage(messages: [a, b], hasMore: false, rev: 12);
      h.transport.onChanges = (after, _) async {
        expect(after, 10);
        return changePage([
          PinChange(11, pinOf(b)),
          MessageChange(12, b),
        ], rev: 12);
      };
      final c = h.make();
      await c.open();
      expect(h.transport.calls, contains('changes:10'));
      expect(c.pin!.message.id, 'b');
      expect(c.syncedRev, 12);
      expect(c.messages.map((m) => m.id), ['a', 'b']);
    });

    test('a pin taken from the state counts as applied at state.rev', () async {
      final h = Harness();
      final a = msg('a', 1, 3);
      h.transport.onState = () async => state(rev: 10, lastSeq: 1, pin: pinOf(a));
      h.transport.onMessages = (_, _) async =>
          MessagePage(messages: [a], hasMore: false, rev: 9);
      h.transport.onChanges = (after, _) async => changePage([
            // An older pin change than the state: must be ignored.
            const PinChange(9, null),
          ], rev: 10, next: 10);
      final c = h.make();
      await c.open();
      expect(c.syncedRev, 10);
      expect(c.pin!.message.id, 'a');
    });

    test('404 on the first load wipes the conversation', () async {
      final h = Harness();
      h.transport.onState = () async => throw const ChatFailure(
          status: 404, code: ChatErrorCode.notFound);
      final c = h.make();
      await c.open();
      expect(c.phase, ChatPhase.lostAccess);
      expect(await h.store.meta(ref), isNull);
    });

    test('an offline first load is an error that retryLoad can recover',
        () async {
      final h = Harness();
      h.transport.onState = () async => throw const ChatFailure.offline();
      final c = h.make();
      await c.open();
      expect(c.phase, ChatPhase.error);
      expect(c.error!.offline, isTrue);
      h.serve(state(rev: 1, lastSeq: 1), [msg('a', 1, 1)]);
      await c.retryLoad();
      expect(c.phase, ChatPhase.ready);
      expect(c.messages.single.id, 'a');
    });
  });

  group('rule 3: late history page', () {
    test('a page that arrives after a delete of one of its messages was applied '
        'is caught up before it is stored', () async {
      final h = Harness(sockets: true);
      final c = await h.open(
          state(rev: 20, lastSeq: 5), [msg('m5', 5, 20, body: 'five')],
          hasMore: true);
      final s = await h.connect(c);
      // The delete of the (uncached, older) message m3 is applied first.
      s.serverSend(h.changeFrame(21, msgJson(msg('m3', 3, 21, tombstone: true))));
      await settle();
      expect(c.syncedRev, 21);
      expect(h.evictor.ids, ['m3']);
      // Now the page, read before the delete, arrives.
      h.transport.onMessages = (before, _) async => MessagePage(
          messages: [msg('m3', 3, 3, body: secret), msg('m4', 4, 4)],
          hasMore: false,
          rev: 20);
      h.transport.onChanges = (after, _) async {
        expect(after, 20);
        return changePage([MessageChange(21, msg('m3', 3, 21, tombstone: true))],
            rev: 21);
      };
      await c.loadOlder();
      await c.idle;
      final m3 = c.messages.firstWhere((m) => m.id == 'm3');
      expect(m3.isTombstone, isTrue);
      expect(m3.body, isNull);
      expect(c.syncedRev, 21, reason: 'older pages never change synced_rev');
      expect(h.store.debugDump(ref).contains(secret), isFalse);
      expect(c.messages.map((m) => m.seq), [3, 4, 5]);
      expect(c.hasMoreHistory, isFalse);
      h.dispose();
    });

    test('a page that is not older than synced_rev needs no catch-up', () async {
      final h = Harness();
      final c = await h.open(state(rev: 20, lastSeq: 5), [msg('m5', 5, 5)],
          hasMore: true);
      h.transport.onMessages = (_, _) async => MessagePage(
          messages: [msg('m4', 4, 4)], hasMore: false, rev: 20);
      final before = h.transport.calls.where((x) => x.startsWith('changes')).length;
      await c.loadOlder();
      expect(h.transport.calls.where((x) => x.startsWith('changes')).length, before);
      expect(c.messages.map((m) => m.id), ['m4', 'm5']);
    });

    test('a message hidden meanwhile is dropped from the late page', () async {
      final h = Harness();
      final c = await h.open(state(rev: 20, lastSeq: 5), [msg('m5', 5, 5)],
          hasMore: true);
      h.transport.onMessages = (_, _) async => MessagePage(
          messages: [msg('m3', 3, 3), msg('m4', 4, 4)], hasMore: false, rev: 10);
      h.transport.onChanges = (after, _) async =>
          changePage([const HiddenChange(15, 'm3', 3)], rev: 20);
      await c.loadOlder();
      expect(c.messages.map((m) => m.id), ['m4', 'm5']);
    });
  });

  group('rules 6 and 7: lower head', () {
    test('a frame before the ack, then an ack and a ping with a lower head: '
        'nothing is reloaded and the outbox stays', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      h.transport.onSend = (m) async => throw const ChatFailure.offline();
      expect(await c.send('queued text'), isTrue);
      await settle();
      expect(c.outbox, hasLength(1));
      final stateCalls = h.transport.calls.where((x) => x == 'state').length;
      final firstPageCalls =
          h.transport.calls.where((x) => x.startsWith('messages')).length;

      await settle();
      final s = h.factory.last;
      s.serverSend({'t': 'ready', 'ping_seconds': 25});
      await settle();
      // The change frame arrives BEFORE the ack of the subscription.
      s.serverSend(h.changeFrame(6, msgJson(msg('b', 2, 6, sender: 'u2'))));
      await settle();
      expect(c.syncedRev, 6);
      h.transport.onChanges = (after, _) async {
        expect(after, 6);
        return changePage(const [], rev: 6);
      };
      s.serverSend({
        't': 'ack', 'id': '1', 'op': 'sub', 'group_id': ref.tenantId,
        'kind': ref.kind, 'subject_id': ref.subjectId, 'rev': 5,
        'my_read_seq': 0, 'others_read_seq': 0, 'can_post': true,
        'can_moderate': false, 'read_only_reason': null,
      });
      await settle();
      s.serverSend({
        't': 'ping',
        'conversations': [
          {
            'group_id': ref.tenantId, 'kind': ref.kind,
            'subject_id': ref.subjectId, 'rev': 5, 'my_read_seq': 0,
            'others_read_seq': 0, 'can_post': true, 'can_moderate': false,
            'read_only_reason': null,
          }
        ]
      });
      await settle();
      expect(h.transport.calls.where((x) => x == 'state').length, stateCalls,
          reason: 'no reload');
      expect(
          h.transport.calls.where((x) => x.startsWith('messages')).length,
          firstPageCalls,
          reason: 'no reload');
      expect(h.transport.calls, contains('changes:6'));
      expect(c.outbox, hasLength(1), reason: 'the outbox stays');
      expect(c.messages.map((m) => m.id), ['a', 'b']);
      expect(s.types, contains('pong'));
      h.dispose();
    });

    test('a changes response with a head below `after` reloads, keeping the '
        'outbox and the remembered ids', () async {
      final h = Harness();
      // Cache of a previous run: synced 20, one message, a tombstone id, an
      // outbox entry.
      await h.store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.add(msg('old', 1, 18, body: 'stale'))
            ..addTombstoneIds.add('gone')
            ..addHiddenIds.add('hid')
            ..putOutbox.add(OutboxEntry(
                clientMsgId: 'q1', body: 'queued', createdAt: DateTime.utc(2026)))
            ..meta = const ConversationMeta(syncedRev: 20, lastSeq: 1, canPost: true));
      h.transport.onState = () async => state(rev: 5, lastSeq: 1);
      h.transport.onSend = (_) async => throw const ChatFailure.offline();
      var restored = false;
      h.transport.onChanges = (after, _) async {
        if (!restored) {
          restored = true;
          return changePage(const [], rev: 5, next: 5); // lower than after=20
        }
        return changePage(const [], rev: after);
      };
      h.transport.onMessages = (_, _) async => MessagePage(
          messages: [msg('fresh', 1, 5, body: 'restored')],
          hasMore: false,
          rev: 5);
      final c = h.make();
      await c.open();
      await c.idle;
      expect(c.syncedRev, 5);
      expect(c.messages.map((m) => m.id), ['fresh']);
      expect(c.outbox.single.clientMsgId, 'q1');
      expect((await h.store.outbox(ref)).single.clientMsgId, 'q1');
      expect(await h.store.tombstoneIds(ref), contains('gone'));
      expect(await h.store.hiddenIds(ref), contains('hid'));
    });
  });

  group('rules 4 and 5: uncached messages, ids that never come back', () {
    test('a reply preview is updated by a delete of an uncached message and a '
        'late send response that still quotes it stays deleted', () async {
      final h = Harness(sockets: true);
      const quoted = ReplyPreview(
          messageId: 'T', seq: 2, state: ReplyState.visible,
          sender: ChatSender(userId: 'u1', name: 'Sara'), excerpt: secret);
      final c = await h.open(state(rev: 10, lastSeq: 10), [
        msg('r', 10, 10, replyTo: quoted),
      ]);
      final s = await h.connect(c);
      expect(c.messages.single.replyTo!.excerpt, secret);
      // T (not cached) is deleted.
      s.serverSend(h.changeFrame(11, msgJson(msg('T', 2, 11, tombstone: true))));
      await settle();
      await c.idle;
      expect(c.messages.map((m) => m.id), ['r'], reason: 'insertion skipped');
      expect(c.messages.single.replyTo!.state, ReplyState.deleted);
      expect(c.messages.single.replyTo!.excerpt, isNull);
      expect(h.store.debugDump(ref).contains(secret), isFalse);
      expect(h.evictor.ids, ['T']);

      // A late send response, older than synced_rev, still quotes T.
      h.transport.onSend = (m) async => msg('s', 11, 8,
          sender: me, clientMsgId: m.clientMsgId,
          replyTo: quoted);
      h.transport.onChanges = (after, _) async {
        expect(after, 8);
        return changePage(const [], rev: 11);
      };
      await c.send('answer', replyToId: 'T');
      await settle();
      await c.idle;
      expect(h.transport.calls, contains('changes:8'));
      final sent = c.messages.firstWhere((m) => m.id == 's');
      expect(sent.replyTo!.state, ReplyState.deleted);
      expect(sent.replyTo!.excerpt, isNull);
      expect(h.store.debugDump(ref).contains(secret), isFalse);
      h.dispose();
    });

    test('a frame with rev <= synced_rev for an uncached message is ignored',
        () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 10, lastSeq: 10), [msg('m10', 10, 10)]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(7, msgJson(msg('x', 5, 7))));
      await settle();
      expect(c.messages.map((m) => m.id), ['m10']);
      expect(c.syncedRev, 10);
      h.dispose();
    });

    test('a hidden item removes the message and the id is remembered', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 10, lastSeq: 3), [
        msg('a', 1, 1, body: secret),
        msg('b', 2, 2, replyTo: const ReplyPreview(
            messageId: 'a', seq: 1, state: ReplyState.visible,
            sender: ChatSender(userId: 'u1', name: 'Sara'), excerpt: secret)),
      ]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(
          11, {'type': 'hidden', 'rev': 11, 'message_id': 'a', 'seq': 1}));
      await settle();
      await c.idle;
      expect(c.messages.map((m) => m.id), ['b']);
      expect(c.messages.single.replyTo!.state, ReplyState.hidden);
      expect(c.messages.single.replyTo!.sender, isNull);
      expect(h.store.debugDump(ref).contains(secret), isFalse);
      expect(await h.store.hiddenIds(ref), {'a'});
      expect(h.evictor.ids, ['a']);
      // A stale copy from any source is not shown again.
      s.serverSend(h.changeFrame(12, msgJson(msg('a', 1, 12, body: secret))));
      await settle();
      expect(c.messages.map((m) => m.id), ['b']);
      // A frame quoting the hidden message as visible is shown as hidden.
      s.serverSend(h.changeFrame(
          13,
          msgJson(msg('c', 3, 13, replyTo: const ReplyPreview(
              messageId: 'a', seq: 1, state: ReplyState.visible,
              sender: ChatSender(userId: 'u1', name: 'Sara'),
              excerpt: secret)))));
      await settle();
      await c.idle;
      expect(c.messages.last.replyTo!.state, ReplyState.hidden);
      expect(h.store.debugDump(ref).contains(secret), isFalse);
      h.dispose();
    });

    test('a pin that names a tombstoned id is not shown', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 10, lastSeq: 2), [msg('a', 1, 1)]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(11, msgJson(msg('a', 1, 11, tombstone: true))));
      await settle();
      s.serverSend(h.changeFrame(12, {
        'type': 'pin', 'rev': 12,
        'pin': pinOf(msg('a', 1, 1, body: secret)).toJson()
      }));
      await settle();
      expect(c.pin, isNull);
      h.dispose();
    });
  });

  group('rule 1: newer wins', () {
    test('an older state never replaces a newer cached one', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 10, lastSeq: 1),
          [msg('a', 1, 9, body: 'new text')]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(8, msgJson(msg('a', 1, 4, body: 'old text'))));
      await settle();
      expect(c.messages.single.body, 'new text');
      s.serverSend(h.changeFrame(11, msgJson(msg('a', 1, 11, body: 'newest'))));
      await settle();
      expect(c.messages.single.body, 'newest');
      h.dispose();
    });

    test('a pin item applies only if its rev is greater than the last pin rev',
        () async {
      final h = Harness(sockets: true);
      final a = msg('a', 1, 1);
      final c = await h.open(
          state(rev: 10, lastSeq: 1, pin: pinOf(a)), [a]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(7, {'type': 'pin', 'rev': 7, 'pin': null}));
      await settle();
      expect(c.pin, isNotNull, reason: 'rev 7 < pin rev 10');
      s.serverSend(h.changeFrame(11, {'type': 'pin', 'rev': 11, 'pin': null}));
      await settle();
      expect(c.pin, isNull);
      h.dispose();
    });

    test('any message item refreshes the cached pin and previews', () async {
      final h = Harness(sockets: true);
      final a = msg('a', 1, 1, body: 'v1');
      final r = msg('r', 2, 2, replyTo: ReplyPreview.of(a));
      final c = await h.open(state(rev: 10, lastSeq: 2, pin: pinOf(a)), [a, r]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(11, msgJson(msg('a', 1, 11, body: 'v2'))));
      await settle();
      expect(c.pin!.message.body, 'v2');
      expect(c.messages.last.replyTo!.excerpt, 'v2');
      h.dispose();
    });
  });

  group('socket frames and catch-up', () {
    test('a gap is filled by catch-up after one second', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      final s = await h.connect(c);
      h.transport.onChanges = (after, _) async {
        expect(after, 5);
        return changePage([
          MessageChange(6, msg('b', 2, 6)),
          MessageChange(7, msg('c', 3, 7)),
          MessageChange(8, msg('d', 4, 8)),
        ], rev: 8);
      };
      s.serverSend(h.changeFrame(8, msgJson(msg('d', 4, 8))));
      await settle();
      expect(c.syncedRev, 5, reason: 'buffered, not applied');
      h.clock.advance(const Duration(milliseconds: 1100));
      await settle();
      expect(c.syncedRev, 8);
      expect(c.messages.map((m) => m.id), ['a', 'b', 'c', 'd']);
      h.dispose();
    });

    test('frames in order advance synced_rev; a buffered frame follows', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(7, msgJson(msg('c', 3, 7))));
      await settle();
      s.serverSend(h.changeFrame(6, msgJson(msg('b', 2, 6))));
      await settle();
      expect(c.syncedRev, 7);
      expect(c.messages.map((m) => m.id), ['a', 'b', 'c']);
      h.dispose();
    });

    test('a null change (private to another user) only advances the counter',
        () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(6, null));
      await settle();
      expect(c.syncedRev, 6);
      h.dispose();
    });

    test('catch-up pages through has_more', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      var call = 0;
      h.transport.onChanges = (after, _) async {
        call++;
        if (call == 1) {
          expect(after, 5);
          return changePage([MessageChange(6, msg('b', 2, 6))],
              rev: 8, next: 6, more: true);
        }
        expect(after, 6);
        return changePage([MessageChange(8, msg('c', 3, 8))], rev: 8);
      };
      c.onHead(const ConversationHead(
          rev: 4, myReadSeq: 0, othersReadSeq: 0, canPost: true, canModerate: false));
      await settle();
      expect(c.syncedRev, 8);
      expect(c.messages.map((m) => m.id), ['a', 'b', 'c']);
    });

    test('polling catches up every 10 s while the socket cannot be opened',
        () async {
      final h = Harness(sockets: true);
      h.factory.failNext = true;
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      var polled = 0;
      h.transport.onChanges = (after, _) async {
        polled++;
        return changePage(const [], rev: after);
      };
      h.clock.advance(const Duration(seconds: 10));
      await settle();
      expect(polled, greaterThanOrEqualTo(1));
      c.setVisible(false);
      polled = 0;
      h.clock.advance(const Duration(seconds: 30));
      await settle();
      expect(polled, 0, reason: 'no polling while the chat is not visible');
      h.dispose();
    });

    test('not_found on sub wipes the conversation with its outbox', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      h.transport.onSend = (_) async => throw const ChatFailure.offline();
      await c.send('queued');
      await settle();
      await settle();
      h.factory.last.serverSend({'t': 'ready', 'ping_seconds': 25});
      await settle();
      h.factory.last
          .serverSend({'t': 'error', 'id': '1', 'code': 'not_found'});
      await settle();
      expect(c.phase, ChatPhase.lostAccess);
      expect(await h.store.outbox(ref), isEmpty);
      expect(await h.store.meta(ref), isNull);
      h.dispose();
    });

    test('an unknown frame type and an unknown change type are ignored', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      final s = await h.connect(c);
      s.serverSend({'t': 'from_the_future', 'x': 1});
      s.serverSendRaw('not json');
      s.serverSend(h.changeFrame(6, {'type': 'new_kind', 'rev': 6}));
      await settle();
      expect(c.syncedRev, 6);
      expect(c.phase, ChatPhase.ready);
      h.dispose();
    });
  });

  group('tombstones erase for real', () {
    test('delete: no text in memory or store, pin gone, evictor called',
        () async {
      final h = Harness(sockets: true);
      final a = msg('a', 1, 1, body: secret, mentions: const [
        Mention(userId: 'u2', offset: 0, length: 3)
      ], reactions: const [
        Reaction(reaction: 'heart', count: 1, userIds: ['u2'])
      ]);
      final r = msg('r', 2, 2, replyTo: ReplyPreview.of(a));
      final c = await h.open(state(rev: 10, lastSeq: 2, pin: pinOf(a)), [a, r]);
      expect(h.store.debugDump(ref).contains(secret), isTrue);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(11, msgJson(msg('a', 1, 11, tombstone: true))));
      await settle();
      await c.idle;
      final dump = h.store.debugDump(ref);
      expect(dump.contains(secret), isFalse);
      expect(c.pin, isNull);
      expect(c.messages.first.isTombstone, isTrue);
      expect(c.messages.first.mentions, isEmpty);
      expect(c.messages.first.reactions, isEmpty);
      expect(c.messages.last.replyTo!.state, ReplyState.deleted);
      expect(h.evictor.ids, ['a']);
      expect(await h.store.tombstoneIds(ref), {'a'});
      h.dispose();
    });

    test('a tombstone from a catch-up of a phone that was offline', () async {
      final h = Harness();
      await h.store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.add(msg('a', 1, 5, body: secret))
            ..meta = const ConversationMeta(syncedRev: 5, lastSeq: 1, canPost: true));
      h.transport.onState = () async => state(rev: 6, lastSeq: 1);
      h.transport.onChanges = (after, _) async {
        expect(after, 5);
        return changePage([MessageChange(6, msg('a', 1, 6, tombstone: true))],
            rev: 6);
      };
      final c = h.make();
      await c.open();
      await c.idle;
      expect(c.messages.single.isTombstone, isTrue);
      expect(c.syncedRev, 6);
      expect(h.store.debugDump(ref).contains(secret), isFalse);
      expect(h.evictor.ids, ['a']);
    });

    test('sender_deleted rewrites cache, previews and drops the id', () async {
      final h = Harness(sockets: true);
      final a = msg('a', 1, 1, sender: 'u9', senderName: 'Reza', mentions: const [
        Mention(userId: 'u9', offset: 0, length: 3)
      ], reactions: const [
        Reaction(reaction: 'fire', count: 2, userIds: ['u9', 'u2'])
      ]);
      final r = msg('r', 2, 2, replyTo: ReplyPreview.of(a));
      final c = await h.open(state(rev: 10, lastSeq: 2, pin: pinOf(a)), [a, r]);
      h.transport.onMembers = () async => const [
            ChatMember(userId: 'u9', name: 'Reza'),
            ChatMember(userId: 'u2', name: 'Ali')
          ];
      await c.reload();
      final s = await h.connect(c, ackRev: 10);
      expect(c.members.map((m) => m.userId), ['u9', 'u2']);
      s.serverSend(h.changeFrame(11, {
        'type': 'sender_deleted', 'rev': 11, 'user_id': 'u9', 'name': 'Reza'
      }));
      await settle();
      await c.idle;
      final first = c.messages.first;
      expect(first.sender.deleted, isTrue);
      expect(first.sender.userId, isNull);
      expect(first.mentions.single.userId, isNull);
      expect(first.reactions.single.userIds, ['u2']);
      expect(c.messages.last.replyTo!.sender!.deleted, isTrue);
      expect(c.pin!.message.sender.deleted, isTrue);
      expect(c.members.map((m) => m.userId), ['u2']);
      expect(h.store.debugDump(ref).contains('u9'), isFalse);
      h.dispose();
    });

    test('sender_deleted without a name only drops the id', () async {
      final h = Harness(sockets: true);
      final a = msg('a', 1, 1, sender: 'u2', reactions: const [
        Reaction(reaction: 'fire', count: 1, userIds: ['u9'])
      ]);
      final c = await h.open(state(rev: 10, lastSeq: 1), [a]);
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(
          11, {'type': 'sender_deleted', 'rev': 11, 'user_id': 'u9', 'name': null}));
      await settle();
      expect(c.messages.single.reactions.single.userIds, isEmpty);
      expect(c.messages.single.sender.deleted, isFalse);
      h.dispose();
    });
  });

  group('404 on a write', () {
    test('a state read decides: still readable means the write failed only',
        () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      h.transport.onReaction = (_, _, _) async => throw const ChatFailure(
          status: 404, code: ChatErrorCode.notFound);
      final f = await c.react('a', 'heart', on: true);
      expect(f!.status, 404);
      expect(c.phase, ChatPhase.ready);
      expect(h.transport.calls.where((x) => x == 'state').length, 2);
    });

    test('a 404 state read wipes the conversation and its outbox', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      h.transport.onSend = (_) async => throw const ChatFailure.offline();
      await c.send('queued');
      await settle();
      h.transport.onReaction = (_, _, _) async => throw const ChatFailure(
          status: 404, code: ChatErrorCode.notFound);
      h.transport.onState = () async => throw const ChatFailure(
          status: 404, code: ChatErrorCode.notFound);
      await c.react('a', 'heart', on: true);
      await c.idle;
      expect(c.phase, ChatPhase.lostAccess);
      expect(await h.store.outbox(ref), isEmpty);
      expect(c.outbox, isEmpty);
    });
  });

  group('session end', () {
    test('wipes the store', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);
      h.auth.ended.add(null);
      await settle();
      expect(c.phase, ChatPhase.ended);
      expect(await h.store.meta(ref), isNull);
      expect(await h.store.messages(ref, limit: 5), isEmpty);
    });
  });
}
