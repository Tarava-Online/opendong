import 'package:chat_kit/chat_kit.dart';
import 'package:chat_kit/testing.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

class RecordingSink implements ChatConversationSink {
  @override
  final ConversationRef ref;
  RecordingSink(this.ref);
  final List<(int, ChatChange?)> changes = [];
  final List<ConversationHead> heads = [];
  final List<(int, int)> reads = [];
  final List<(String, int)> typing = [];
  final List<ChatErrorCode> errors = [];
  int connected = 0;

  @override
  void onChangeFrame(int rev, ChatChange? change) => changes.add((rev, change));
  @override
  void onConnected() => connected++;
  @override
  void onHead(ConversationHead head) => heads.add(head);
  @override
  void onReadFrame(int myReadSeq, int othersReadSeq) =>
      reads.add((myReadSeq, othersReadSeq));
  @override
  void onSubscribeError(ChatErrorCode code) => errors.add(code);
  @override
  void onTypingFrame(String userId, int ttlSeconds) =>
      typing.add((userId, ttlSeconds));
}

class Rig {
  final transport = FakeTransport();
  final factory = FakeSocketFactory();
  final auth = FakeAuth();
  final clock = FakeChatClock();
  late final ChatSocketManager m = ChatSocketManager(
      transport: transport,
      factory: factory,
      auth: auth,
      clock: clock,
      random: FullRandom());
  final sink = RecordingSink(ref);

  Future<FakeSocket> up() async {
    m.attach(ref, sink);
    await settle();
    final s = factory.last;
    s.serverSend({'t': 'ready', 'ping_seconds': 25});
    await settle();
    return s;
  }
}

void main() {
  test('connect: ticket, auth first, ready, then sub; no credentials in the '
      'URL (the factory is given none)', () async {
    final r = Rig();
    r.m.attach(ref, r.sink);
    await settle();
    expect(r.transport.calls, ['ticket']);
    final s = r.factory.last;
    expect(s.types, ['auth']);
    expect(s.sent.first['ticket'], 'odw1_ticket');
    expect(r.m.state, ChatConnectionState.connecting);
    s.serverSend({'t': 'ready', 'ping_seconds': 25});
    await settle();
    expect(r.m.state, ChatConnectionState.connected);
    expect(s.types, ['auth', 'sub']);
    final sub = s.sent.last;
    expect(sub['group_id'], 'g1');
    expect(sub['kind'], 'event');
    expect(sub['subject_id'], 's1');
    expect((sub['id'] as String).length, inInclusiveRange(1, 36));
    expect(r.sink.connected, 1);
    r.m.dispose();
  });

  test('frames are routed: ack, change, read, typing, ping with pong', () async {
    final r = Rig();
    final s = await r.up();
    final conv = {'group_id': 'g1', 'kind': 'event', 'subject_id': 's1'};
    s.serverSend({
      't': 'ack', 'id': '1', 'op': 'sub', ...conv, 'rev': 9, 'my_read_seq': 3,
      'others_read_seq': 4, 'can_post': true, 'can_moderate': true,
      'read_only_reason': null
    });
    s.serverSend({
      't': 'change', ...conv, 'rev': 10,
      'change': {'type': 'pin', 'rev': 10, 'pin': null}
    });
    s.serverSend({'t': 'change', ...conv, 'rev': 11, 'change': null});
    s.serverSend({'t': 'read', ...conv, 'my_read_seq': 5, 'others_read_seq': 6});
    s.serverSend({'t': 'typing', ...conv, 'user_id': 'u2', 'ttl': 5});
    s.serverSend({
      't': 'ping',
      'conversations': [
        {...conv, 'rev': 11, 'my_read_seq': 5, 'others_read_seq': 6,
          'can_post': false, 'can_moderate': false, 'read_only_reason': 'cancelled'}
      ]
    });
    s.serverSend({'t': 'change', 'group_id': 'other', 'kind': 'event',
        'subject_id': 'x', 'rev': 1, 'change': null});
    await settle();
    expect(r.sink.heads.first.rev, 9);
    expect(r.sink.heads.first.canModerate, isTrue);
    expect(r.sink.heads.last.readOnlyReason, 'cancelled');
    expect(r.sink.heads.last.canPost, isFalse);
    expect(r.sink.changes.map((c) => c.$1), [10, 11]);
    expect(r.sink.changes[0].$2, isA<PinChange>());
    expect(r.sink.changes[1].$2, isNull);
    expect(r.sink.reads, [(5, 6)]);
    expect(r.sink.typing, [('u2', 5)]);
    expect(s.types.last, 'pong');
    r.m.dispose();
  });

  test('an error answering sub reaches the sink', () async {
    final r = Rig();
    final s = await r.up();
    final id = s.sent.last['id'];
    s.serverSend({'t': 'error', 'id': id, 'code': 'not_found'});
    await settle();
    expect(r.sink.errors, [ChatErrorCode.notFound]);
    r.m.dispose();
  });

  group('reconnect', () {
    test('exponential backoff 1, 2, 4, 8, 16, 30 s (jitter factor 1.0)',
        () async {
      final r = Rig();
      r.m.attach(ref, r.sink);
      await settle();
      for (final secs in [1, 2, 4, 8, 16, 30, 30]) {
        final sockets = r.factory.sockets.length;
        r.factory.last.serverClose(1012);
        await settle();
        r.clock.advance(Duration(seconds: secs) - const Duration(milliseconds: 1));
        await settle();
        expect(r.factory.sockets.length, sockets, reason: 'before $secs s');
        r.clock.advance(const Duration(milliseconds: 1));
        await settle();
        expect(r.factory.sockets.length, sockets + 1, reason: 'at $secs s');
      }
      expect(r.transport.calls.where((c) => c == 'ticket').length, 8,
          reason: 'a new ticket every time');
      r.m.dispose();
    });

    test('jitter stays between half and full delay', () async {
      final r = Rig();
      final m2 = ChatSocketManager(
          transport: r.transport,
          factory: r.factory,
          auth: r.auth,
          clock: r.clock,
          random: _Half());
      m2.attach(ref, r.sink);
      await settle();
      r.factory.last.serverClose(1013);
      await settle();
      final n = r.factory.sockets.length;
      r.clock.advance(const Duration(milliseconds: 500));
      await settle();
      expect(r.factory.sockets.length, n + 1);
      m2.dispose();
      r.m.dispose();
    });

    test('the counter resets after a connection that lasted 60 s', () async {
      final r = Rig();
      var s = await r.up();
      // Two quick failures: the next delay would be 4 s.
      for (final secs in [1, 2]) {
        s.serverClose(1012);
        await settle();
        r.clock.advance(Duration(seconds: secs));
        await settle();
        s = r.factory.last;
        s.serverSend({'t': 'ready', 'ping_seconds': 25});
        await settle();
      }
      expect(r.m.attempt, 2);
      // This connection lives 70 s (pings keep it alive), then drops.
      for (var i = 0; i < 7; i++) {
        r.clock.advance(const Duration(seconds: 10));
        s.serverSend({'t': 'ping', 'conversations': []});
        await settle();
      }
      s.serverClose(1012);
      await settle();
      final n = r.factory.sockets.length;
      r.clock.advance(const Duration(seconds: 1));
      await settle();
      expect(r.factory.sockets.length, n + 1, reason: 'back to the 1 s step');
      r.m.dispose();
    });

    test('a failing ticket or open schedules a retry', () async {
      final r = Rig();
      r.factory.failNext = true;
      r.m.attach(ref, r.sink);
      await settle();
      expect(r.factory.sockets, isEmpty);
      expect(r.m.state, ChatConnectionState.disconnected);
      r.clock.advance(const Duration(seconds: 1));
      await settle();
      expect(r.factory.sockets, hasLength(1));
      r.m.dispose();
    });

    test('a 429 on the ticket waits Retry-After', () async {
      final r = Rig();
      var n = 0;
      r.transport.onTicket = () async {
        if (n++ == 0) {
          throw const ChatFailure(
              status: 429, retryAfter: Duration(seconds: 20));
        }
        return 'odw1_x';
      };
      r.m.attach(ref, r.sink);
      await settle();
      r.clock.advance(const Duration(seconds: 19));
      await settle();
      expect(r.factory.sockets, isEmpty);
      r.clock.advance(const Duration(seconds: 1));
      await settle();
      expect(r.factory.sockets, hasLength(1));
      r.m.dispose();
    });

    test('silence for 60 s drops the socket and reconnects', () async {
      final r = Rig();
      await r.up();
      r.clock.advance(const Duration(seconds: 61));
      await settle();
      r.clock.advance(const Duration(seconds: 2));
      await settle();
      expect(r.factory.sockets, hasLength(2));
      r.m.dispose();
    });

    test('no ready within 5 s closes and reconnects', () async {
      final r = Rig();
      r.m.attach(ref, r.sink);
      await settle();
      r.clock.advance(const Duration(seconds: 6));
      await settle();
      r.clock.advance(const Duration(seconds: 2));
      await settle();
      expect(r.factory.sockets, hasLength(2));
      r.m.dispose();
    });
  });

  group('close codes', () {
    test('4401: refresh the tokens first, then reconnect', () async {
      final r = Rig();
      final s = await r.up();
      s.serverClose(4401);
      await settle();
      expect(r.auth.refreshCalls, 1);
      r.clock.advance(const Duration(seconds: 2));
      await settle();
      expect(r.factory.sockets, hasLength(2));
      r.m.dispose();
    });

    test('4401 with a failed refresh ends the session: no reconnect', () async {
      final r = Rig();
      r.auth.refreshResult = false;
      final s = await r.up();
      s.serverClose(4401);
      await settle();
      r.clock.advance(const Duration(minutes: 5));
      await settle();
      expect(r.factory.sockets, hasLength(1));
      expect(r.m.state, ChatConnectionState.ended);
      r.m.dispose();
    });

    test('4403: reconnect and resubscribe', () async {
      final r = Rig();
      final s = await r.up();
      s.serverClose(4403);
      await settle();
      r.clock.advance(const Duration(milliseconds: 100));
      await settle();
      expect(r.factory.sockets, hasLength(2));
      r.factory.last.serverSend({'t': 'ready', 'ping_seconds': 25});
      await settle();
      expect(r.factory.last.types, ['auth', 'sub']);
      r.m.dispose();
    });

    test('4409: backoff, and only while visible', () async {
      final r = Rig();
      final s = await r.up();
      s.serverClose(4409);
      await settle();
      r.m.setForeground(false);
      r.clock.advance(const Duration(seconds: 10));
      await settle();
      expect(r.factory.sockets, hasLength(1), reason: 'in the background');
      r.m.setForeground(true);
      await settle();
      expect(r.factory.sockets, hasLength(2));
      r.m.dispose();
    });

    test('4429: waits at least 30 s', () async {
      final r = Rig();
      final s = await r.up();
      s.serverClose(4429);
      await settle();
      r.clock.advance(const Duration(seconds: 29));
      await settle();
      expect(r.factory.sockets, hasLength(1));
      r.clock.advance(const Duration(seconds: 1));
      await settle();
      expect(r.factory.sockets, hasLength(2));
      r.m.dispose();
    });

    test('1009, 1012, 1013, 4400, 1000 and unknown codes reconnect with backoff',
        () async {
      for (final code in [1009, 1012, 1013, 4400, 1000, 4999, 1006]) {
        final r = Rig();
        final s = await r.up();
        s.serverClose(code);
        await settle();
        r.clock.advance(const Duration(seconds: 1));
        await settle();
        expect(r.factory.sockets, hasLength(2), reason: 'code $code');
        r.m.dispose();
      }
    });
  });

  group('lifecycle', () {
    test('the socket is open only in the foreground', () async {
      final r = Rig();
      final s = await r.up();
      r.m.setForeground(false);
      await settle();
      expect(s.closedByClientWith, 1000);
      expect(r.m.state, ChatConnectionState.disconnected);
      r.clock.advance(const Duration(minutes: 1));
      await settle();
      expect(r.factory.sockets, hasLength(1));
      r.m.setForeground(true);
      await settle();
      expect(r.factory.sockets, hasLength(2));
      r.m.dispose();
    });

    test('sessionEnded closes and stops reconnecting', () async {
      final r = Rig();
      final s = await r.up();
      r.auth.ended.add(null);
      await settle();
      expect(s.closedByClientWith, 1000);
      expect(r.m.state, ChatConnectionState.ended);
      r.clock.advance(const Duration(minutes: 5));
      await settle();
      expect(r.factory.sockets, hasLength(1));
      r.m.dispose();
    });

    test('detaching the last conversation closes the socket', () async {
      final r = Rig();
      final s = await r.up();
      r.m.detach(ref);
      await settle();
      expect(s.closedByClientWith, 1000);
      r.m.dispose();
    });

    test('a second conversation is subscribed on the open socket and unsub on '
        'detach', () async {
      final r = Rig();
      final s = await r.up();
      const ref2 = ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 's2');
      final sink2 = RecordingSink(ref2);
      r.m.attach(ref2, sink2);
      await settle();
      expect(s.framesOf('sub').last['subject_id'], 's2');
      r.m.detach(ref2);
      expect(s.framesOf('unsub').single['subject_id'], 's2');
      r.m.dispose();
    });

    test('sendTyping needs a ready socket and an attached conversation',
        () async {
      final r = Rig();
      expect(r.m.sendTyping(ref), isFalse);
      final s = await r.up();
      expect(r.m.sendTyping(ref), isTrue);
      expect(s.types.last, 'typing');
      expect(s.sent.last.keys.toSet(),
          {'t', 'group_id', 'kind', 'subject_id'});
      r.m.dispose();
    });

    test('more than 20 conversations: the rest is told to poll', () async {
      final r = Rig();
      final sinks = <RecordingSink>[];
      for (var i = 0; i < 21; i++) {
        final rf = ConversationRef(tenantId: 'g1', kind: 'event', subjectId: 'c$i');
        final sk = RecordingSink(rf);
        sinks.add(sk);
        r.m.attach(rf, sk);
      }
      await settle();
      r.factory.last.serverSend({'t': 'ready', 'ping_seconds': 25});
      await settle();
      expect(r.factory.last.framesOf('sub'), hasLength(20));
      expect(sinks.last.errors, [ChatErrorCode.limitReached]);
      r.m.dispose();
    });
  });
}

class _Half extends FullRandom {
  @override
  double nextDouble() => 0.0; // factor 0.5
}
