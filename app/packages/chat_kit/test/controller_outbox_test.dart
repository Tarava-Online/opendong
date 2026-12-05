import 'dart:async';

import 'package:chat_kit/chat_kit.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';
import 'support/harness.dart';

const adrBody = 'حتماً \u{1F389} @علی می‌آیی؟';

ChatMessage serverCopy(OutgoingMessage m, {int seq = 2, int rev = 6}) =>
    msg('s$seq', seq, rev,
        sender: me, senderName: 'Me', clientMsgId: m.clientMsgId, body: m.body);

Future<ChatController> openReady(Harness h) =>
    h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 5)]);

void main() {
  group('outbox', () {
    test('a message is stored with its client_msg_id before the first attempt, '
        'and shown optimistically', () async {
      final h = Harness();
      final c = await openReady(h);
      final gate = Completer<ChatMessage>();
      h.transport.onSend = (m) => gate.future;
      expect(await c.send('hello there'), isTrue);
      await settle();
      final stored = await h.store.outbox(ref);
      expect(stored.single.clientMsgId, 'cid-1');
      expect(stored.single.status, OutboxStatus.pending);
      expect(c.items.last, isA<OutboxItem>());
      expect((c.items.last as OutboxItem).tick, ChatTick.pending);
      expect(h.transport.sent.single.clientMsgId, 'cid-1');
      gate.complete(serverCopy(h.transport.sent.single));
      await settle();
      expect(await h.store.outbox(ref), isEmpty);
      expect(c.outbox, isEmpty);
      final item = c.items.last as MessageItem;
      expect(item.tick, ChatTick.sent);
      expect(item.isMine, isTrue);
    });

    test('retries with backoff keep the same client_msg_id (replay-safe)',
        () async {
      final h = Harness();
      final c = await openReady(h);
      var attempts = 0;
      h.transport.onSend = (m) async {
        attempts++;
        if (attempts <= 3) throw const ChatFailure.offline();
        return serverCopy(m);
      };
      await c.send('retry me');
      await settle();
      expect(attempts, 1);
      expect(c.isOffline, isTrue);
      h.clock.advance(const Duration(milliseconds: 900));
      await settle();
      expect(attempts, 1, reason: 'first delay is 1 s');
      h.clock.advance(const Duration(milliseconds: 200));
      await settle();
      expect(attempts, 2);
      h.clock.advance(const Duration(seconds: 2));
      await settle();
      expect(attempts, 3);
      h.clock.advance(const Duration(seconds: 4));
      await settle();
      expect(attempts, 4);
      expect(c.outbox, isEmpty);
      expect({for (final m in h.transport.sent) m.clientMsgId}, {'cid-1'});
      expect((await h.store.outbox(ref)), isEmpty);
    });

    test('the backoff table is 1, 2, 4, 8, 16, 30 seconds', () async {
      final h = Harness();
      final c = await openReady(h);
      var attempts = 0;
      h.transport.onSend = (m) async {
        attempts++;
        throw const ChatFailure(status: 503, code: ChatErrorCode.unavailable);
      };
      await c.send('x');
      await settle();
      for (final s in [1, 2, 4, 8, 16, 30, 30]) {
        final before = attempts;
        h.clock.advance(Duration(seconds: s) - const Duration(milliseconds: 1));
        await settle();
        expect(attempts, before, reason: 'before $s s');
        h.clock.advance(const Duration(milliseconds: 1));
        await settle();
        expect(attempts, before + 1, reason: 'at $s s');
      }
      expect(c.outbox.single.status, OutboxStatus.pending);
    });

    test('429 waits Retry-After', () async {
      final h = Harness();
      final c = await openReady(h);
      var attempts = 0;
      h.transport.onSend = (m) async {
        attempts++;
        if (attempts == 1) {
          throw const ChatFailure(
              status: 429,
              code: ChatErrorCode.rateLimited,
              retryAfter: Duration(seconds: 7));
        }
        return serverCopy(m);
      };
      await c.send('slow down');
      await settle();
      h.clock.advance(const Duration(seconds: 6));
      await settle();
      expect(attempts, 1);
      h.clock.advance(const Duration(seconds: 1));
      await settle();
      expect(attempts, 2);
      expect(c.outbox, isEmpty);
    });

    test('a 400 marks the message failed and the queue continues', () async {
      final h = Harness();
      final c = await openReady(h);
      h.transport.onSend = (m) async {
        if (m.body == 'bad') {
          throw const ChatFailure(
              status: 400, code: ChatErrorCode.invalidMessage);
        }
        return serverCopy(m, seq: 2);
      };
      await c.send('bad');
      await c.send('good');
      await settle();
      expect(c.outbox.single.body, 'bad');
      expect(c.outbox.single.status, OutboxStatus.failed);
      expect(c.outbox.single.failureCode, ChatErrorCode.invalidMessage);
      expect(c.messages.last.body, 'good');
      final stored = await h.store.outbox(ref);
      expect(stored.single.status, OutboxStatus.failed);
      expect((c.items.last as OutboxItem).tick, ChatTick.failed);
    });

    test('one send in flight at a time, in order', () async {
      final h = Harness();
      final c = await openReady(h);
      final gates = <Completer<ChatMessage>>[];
      h.transport.onSend = (m) {
        final g = Completer<ChatMessage>();
        gates.add(g);
        return g.future;
      };
      await c.send('one');
      await c.send('two');
      await settle();
      expect(gates, hasLength(1));
      gates[0].complete(serverCopy(h.transport.sent[0], seq: 2, rev: 6));
      await settle();
      expect(gates, hasLength(2));
      expect(h.transport.sent.map((m) => m.body), ['one', 'two']);
      gates[1].complete(serverCopy(h.transport.sent[1], seq: 3, rev: 7));
      await settle();
      expect(c.outbox, isEmpty);
    });

    test('manual retry sends the same id again', () async {
      final h = Harness();
      final c = await openReady(h);
      var fail = true;
      h.transport.onSend = (m) async {
        if (fail) {
          throw const ChatFailure(status: 403, code: ChatErrorCode.chatReadOnly);
        }
        return serverCopy(m);
      };
      await c.send('later');
      await settle();
      expect(c.outbox.single.status, OutboxStatus.failed);
      fail = false;
      await c.retryOutbox('cid-1');
      await settle();
      expect(c.outbox, isEmpty);
      expect({for (final m in h.transport.sent) m.clientMsgId}, {'cid-1'});
    });

    test('retry after the reply target was deleted: no reply and a new id',
        () async {
      final h = Harness();
      final c = await openReady(h);
      h.transport.onSend = (m) async {
        if (m.replyToId != null) {
          throw const ChatFailure(status: 409, code: ChatErrorCode.messageDeleted);
        }
        return serverCopy(m);
      };
      await c.send('answer', replyToId: 'a');
      await settle();
      expect(c.outbox.single.status, OutboxStatus.failed);
      expect(c.outbox.single.failureCode, ChatErrorCode.messageDeleted);
      await c.retryOutbox('cid-1');
      await settle();
      expect(h.transport.sent.last.replyToId, isNull);
      expect(h.transport.sent.last.clientMsgId, 'cid-2');
      expect(c.outbox, isEmpty);
    });

    test('a client_msg_id conflict is retried with a new id', () async {
      final h = Harness();
      final c = await openReady(h);
      var n = 0;
      h.transport.onSend = (m) async {
        if (n++ == 0) {
          throw const ChatFailure(
              status: 409, code: ChatErrorCode.clientMsgIdConflict);
        }
        return serverCopy(m);
      };
      await c.send('same');
      await settle();
      await c.retryOutbox('cid-1');
      await settle();
      expect(h.transport.sent.last.clientMsgId, 'cid-2');
    });

    test('discard removes the entry from memory and store', () async {
      final h = Harness();
      final c = await openReady(h);
      h.transport.onSend = (m) async =>
          throw const ChatFailure(status: 400, code: ChatErrorCode.invalidMessage);
      await c.send('nope');
      await settle();
      await c.discardOutbox('cid-1');
      await c.idle;
      expect(c.outbox, isEmpty);
      expect(await h.store.outbox(ref), isEmpty);
    });

    test('the outbox survives an app restart and is sent by the new controller',
        () async {
      final h = Harness();
      final c = await openReady(h);
      h.transport.onSend = (m) async => throw const ChatFailure.offline();
      await c.send('survive');
      await settle();
      c.dispose();
      // "Restart": a new controller on the same store.
      final sent = <OutgoingMessage>[];
      h.transport.onSend = (m) async {
        sent.add(m);
        return serverCopy(m);
      };
      final c2 = h.make();
      await c2.open();
      await settle();
      expect(sent.single.clientMsgId, 'cid-1');
      expect(sent.single.body, 'survive');
      expect(c2.outbox, isEmpty);
      expect(await h.store.outbox(ref), isEmpty);
    });

    test('a frame that arrives before the HTTP response reconciles by '
        'client_msg_id; the response then changes nothing', () async {
      final h = Harness(sockets: true);
      final c = await openReady(h);
      final s = await h.connect(c);
      final gate = Completer<ChatMessage>();
      h.transport.onSend = (m) => gate.future;
      await c.send('both ways');
      await settle();
      final copy = serverCopy(h.transport.sent.single, seq: 2, rev: 6);
      s.serverSend(h.changeFrame(6, msgJson(copy)));
      await settle();
      expect(c.outbox, isEmpty);
      expect(c.messages.map((m) => m.id), ['a', 's2']);
      gate.complete(copy);
      await settle();
      expect(c.messages.map((m) => m.id), ['a', 's2']);
      expect(c.outbox, isEmpty);
      h.dispose();
    });

    test('mentions go out in code points, not UTF-16 units (ADR example)',
        () async {
      final h = Harness();
      final c = await openReady(h);
      h.transport.onSend = (m) async => serverCopy(m);
      final at = adrBody.indexOf('@');
      expect(at, 9, reason: 'UTF-16 index of the @');
      await c.send(adrBody, mentions: [
        MentionDraft(userId: 'u2', start: at, end: at + 4),
      ]);
      await settle();
      final m = h.transport.sent.single.mentions.single;
      expect(m.userId, 'u2');
      expect(m.offset, 8);
      expect(m.length, 4);
      expect(adrBody.runes.length, 20);
    });

    test('invalid drafts are dropped instead of sent', () async {
      final h = Harness();
      final c = await openReady(h);
      h.transport.onSend = (m) async => serverCopy(m);
      await c.send('hello world', mentions: const [
        MentionDraft(userId: 'u2', start: 0, end: 3), // no @
        MentionDraft(userId: 'u2', start: 3, end: 90), // out of range
      ]);
      await settle();
      expect(h.transport.sent.single.mentions, isEmpty);
    });

    test('nothing is sent when read-only, blank or too long', () async {
      final h = Harness();
      final c = await h.open(
          state(rev: 5, lastSeq: 1, canPost: false, readOnly: 'cancelled'),
          [msg('a', 1, 5)]);
      expect(await c.send('hi'), isFalse);
      final h2 = Harness();
      final c2 = await openReady(h2);
      expect(await c2.send('  \n '), isFalse);
      expect(await c2.send('x' * 4001), isFalse);
      expect(await c2.send('\u{1F389}' * 4000), isTrue);
      expect(h.transport.sent, isEmpty);
    });

    test('a 404 on send decides through a state read', () async {
      final h = Harness();
      final c = await openReady(h);
      h.transport.onSend = (m) async => throw const ChatFailure(
          status: 404, code: ChatErrorCode.notFound);
      await c.send('reply to hidden', replyToId: 'x');
      await settle();
      expect(c.phase, ChatPhase.ready);
      expect(c.outbox.single.status, OutboxStatus.failed);
      expect(c.outbox.single.failureCode, ChatErrorCode.notFound);
      // Now the conversation itself is gone.
      h.transport.onState = () async =>
          throw const ChatFailure(status: 404, code: ChatErrorCode.notFound);
      await c.retryOutbox('cid-1');
      await settle();
      expect(c.phase, ChatPhase.lostAccess);
      expect(await h.store.outbox(ref), isEmpty);
    });
  });

  group('ticks', () {
    test('sent, then seen when others_read_seq reaches seq; never taken back',
        () async {
      final h = Harness(sockets: true);
      final own = msg('own', 2, 5, sender: me);
      final c = await h.open(state(rev: 5, lastSeq: 2), [msg('a', 1, 5), own]);
      expect(c.tickFor(own), ChatTick.sent);
      final s = await h.connect(c);
      s.serverSend({
        't': 'read', 'group_id': ref.tenantId, 'kind': ref.kind,
        'subject_id': ref.subjectId, 'my_read_seq': 0, 'others_read_seq': 2
      });
      await settle();
      expect(c.tickFor(own), ChatTick.seen);
      // others_read_seq drops (an account was deleted): the tick stays.
      s.serverSend({
        't': 'read', 'group_id': ref.tenantId, 'kind': ref.kind,
        'subject_id': ref.subjectId, 'my_read_seq': 0, 'others_read_seq': 0
      });
      await settle();
      expect(c.tickFor(own), ChatTick.seen);
      expect(c.othersReadSeq, 2);
      expect(c.tickFor(msg('other', 1, 1)), isNull, reason: 'not mine');
      h.dispose();
    });

    test('an acked message that is already read shows two ticks', () async {
      final h = Harness();
      final own = msg('own', 1, 5, sender: me);
      final c = await h.open(state(rev: 5, lastSeq: 1, others: 1), [own]);
      expect((c.items.whereType<MessageItem>().single).tick, ChatTick.seen);
    });
  });
}
