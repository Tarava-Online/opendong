import 'package:chat_kit/chat_kit.dart';
import 'package:dio/dio.dart';
import 'package:dongino/chat/chat_socket.dart';
import 'package:dongino/chat/chat_transport.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/chat.dart';
import '../helpers/fakes.dart';

const _conv = '/v1/groups/g1/chats/event/e1';
const _ticket = 'odw1_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA';

void main() {
  late FakeAdapter adapter;
  late DioChatTransport transport;
  var answer = (RecordedRequest r) => jsonBody(200, chatMessageJson());

  setUp(() {
    answer = (r) => jsonBody(200, chatMessageJson());
    adapter = FakeAdapter((r) => answer(r));
    transport = DioChatTransport(fakeDio(adapter));
  });

  RecordedRequest last() => adapter.requests.last;

  test('state, messages, changes, members and summaries', () async {
    answer = (r) => jsonBody(200, chatStateJson(lastSeq: 4));
    final state = await transport.state(chatRef);
    expect((last().method, last().path), ('GET', _conv));
    expect(state.lastSeq, 4);
    expect(state.canPost, isTrue);

    answer = (r) => jsonBody(200, chatPageJson([chatMessageJson()], rev: 3));
    final page = await transport.messages(chatRef, beforeSeq: 9, limit: 20);
    expect(last().path, '$_conv/messages');
    expect(last().uri.queryParameters, {'before_seq': '9', 'limit': '20'});
    expect(page.messages.single.body, 'سلام');

    await transport.messages(chatRef);
    expect(last().uri.queryParameters, {'limit': '50'});

    answer = (r) => jsonBody(200, chatChangesJson(rev: 5));
    final changes = await transport.changes(chatRef, after: 2);
    expect(last().path, '$_conv/changes');
    expect(last().uri.queryParameters, {'after': '2', 'limit': '100'});
    expect(changes.rev, 5);

    answer = (r) => jsonBody(200, chatMembersJson());
    final members = await transport.members(chatRef);
    expect(last().path, '$_conv/members');
    expect(members.map((m) => m.userId), [chatMeId, 'u2']);

    answer = (r) => jsonBody(200, [
      {
        'kind': 'event',
        'subject_id': 'e1',
        'rev': 2,
        'last_seq': 2,
        'unread': 1,
        'last_message': chatMessageJson(),
      },
    ]);
    final list = await transport.summaries('g1');
    expect(last().path, '/v1/groups/g1/chats');
    expect(list.single.unread, 1);
  });

  test('send, edit, delete, hide', () async {
    answer = (r) => jsonBody(201, chatMessageJson(body: 'hi'));
    final sent = await transport.send(
      chatRef,
      const OutgoingMessage(
        clientMsgId: 'c-1',
        body: '@سارا hi',
        replyToId: 'm0',
        mentions: [MentionInput(userId: 'u2', offset: 0, length: 5)],
      ),
    );
    expect((last().method, last().path), ('POST', '$_conv/messages'));
    expect(last().body, {
      'client_msg_id': 'c-1',
      'body': '@سارا hi',
      'reply_to_id': 'm0',
      'mentions': [
        {'user_id': 'u2', 'offset': 0, 'length': 5},
      ],
    });
    expect(sent.body, 'hi');

    // 200 is the replay of the same send.
    answer = (r) => jsonBody(200, chatMessageJson(body: 'hi'));
    expect((await transport.send(chatRef, const OutgoingMessage(
      clientMsgId: 'c-1', body: 'hi'))).id, 'm1');

    await transport.edit(chatRef, 'm1', 'new', const []);
    expect((last().method, last().path), ('PATCH', '$_conv/messages/m1'));
    expect(last().body, {'body': 'new', 'mentions': <Object?>[]});

    answer = (r) => jsonBody(200, chatMessageJson(deleted: true));
    final tombstone = await transport.deleteForEveryone(chatRef, 'm1');
    expect((last().method, last().path), ('DELETE', '$_conv/messages/m1'));
    expect(tombstone.isTombstone, isTrue);
    expect(tombstone.body, isNull);

    answer = (r) => jsonBody(204, null);
    await transport.deleteForMe(chatRef, 'm1');
    expect((last().method, last().path), ('PUT', '$_conv/messages/m1/hidden'));
  });

  test('reactions, pin, read', () async {
    await transport.setReaction(chatRef, 'm1', 'like', true);
    expect((last().method, last().path),
        ('PUT', '$_conv/messages/m1/reactions/like'));
    await transport.setReaction(chatRef, 'm1', 'like', false);
    expect((last().method, last().path),
        ('DELETE', '$_conv/messages/m1/reactions/like'));

    answer = (r) => jsonBody(200, chatStateJson());
    await transport.setPin(chatRef, 'm1');
    expect((last().method, last().path), ('PUT', '$_conv/pin'));
    expect(last().body, {'message_id': 'm1'});
    await transport.setPin(chatRef, null);
    expect((last().method, last().path), ('DELETE', '$_conv/pin'));

    answer = (r) => jsonBody(200, {
      'my_read_seq': 3,
      'others_read_seq': 1,
      'unread': 0,
    });
    final read = await transport.markRead(chatRef, 3);
    expect((last().method, last().path), ('PUT', '$_conv/read'));
    expect(last().body, {'last_read_seq': 3});
    expect(read.myReadSeq, 3);
  });

  test('the ticket is requested with POST and never put in a URL', () async {
    answer = (r) => jsonBody(201, {'ticket': _ticket, 'expires_in': 30});
    expect(await transport.socketTicket(), _ticket);
    expect((last().method, last().path), ('POST', '/v1/chat/ws-ticket'));

    answer = (r) => jsonBody(200, chatMessageJson());
    await transport.send(chatRef, const OutgoingMessage(
      clientMsgId: 'c', body: 'x'));
    for (final r in adapter.requests) {
      final url = r.uri.toString();
      expect(url, isNot(contains(_ticket)));
      expect(url.toLowerCase(), isNot(contains('token')));
      expect(url.toLowerCase(), isNot(contains('ticket=')));
      expect(r.uri.queryParameters.keys.toSet().difference(
          {'before_seq', 'limit', 'after'}), isEmpty);
    }
  });

  group('errors become ChatFailure', () {
    Future<ChatFailure> failure(Future<Object?> Function() call) async {
      try {
        await call();
      } on ChatFailure catch (e) {
        return e;
      }
      fail('did not throw');
    }

    test('a 404 is not found', () async {
      answer = (r) => errorBody(404, 'not_found');
      final f = await failure(() => transport.state(chatRef));
      expect(f.status, 404);
      expect(f.isNotFound, isTrue);
      expect(f.code, ChatErrorCode.notFound);
    });

    test('contract codes are kept, unknown ones are unknown', () async {
      answer = (r) => errorBody(403, 'chat_read_only');
      expect((await failure(() => transport.send(chatRef,
          const OutgoingMessage(clientMsgId: 'c', body: 'x')))).code,
          ChatErrorCode.chatReadOnly);
      answer = (r) => errorBody(409, 'message_deleted');
      expect((await failure(() => transport.edit(chatRef, 'm', 'x', const [])))
          .code, ChatErrorCode.messageDeleted);
      answer = (r) => errorBody(400, 'something_new');
      expect((await failure(() => transport.state(chatRef))).code,
          ChatErrorCode.unknown);
    });

    test('429 carries Retry-After and is retryable', () async {
      answer = (r) => errorBody(429, 'rate_limited', headers: {
        'retry-after': ['7'],
      });
      final f = await failure(() => transport.markRead(chatRef, 1));
      expect(f.retryAfter, const Duration(seconds: 7));
      expect(f.isRetryable, isTrue);
    });

    test('503 is retryable', () async {
      answer = (r) => errorBody(503, 'unavailable');
      final f = await failure(() => transport.socketTicket());
      expect(f.status, 503);
      expect(f.isRetryable, isTrue);
    });

    test('no network is offline', () async {
      adapter = FakeAdapter((r) => throw DioException.connectionError(
          requestOptions: r.uri.hasEmptyPath
              ? RequestOptions()
              : RequestOptions(path: r.path),
          reason: 'down'));
      transport = DioChatTransport(fakeDio(adapter));
      final f = await failure(() => transport.state(chatRef));
      expect(f.offline, isTrue);
      expect(f.isRetryable, isTrue);
    });

    test('a 2xx that is not the contract is a non retryable failure',
        () async {
      answer = (r) => jsonBody(201, {'no_ticket': true});
      final f = await failure(() => transport.socketTicket());
      expect(f.status, 422);
      expect(f.isRetryable, isFalse);
    });

    test('the failure carries no text of the answer', () async {
      answer = (r) => jsonBody(400, {
        'error': 'invalid_message',
        'detail': 'secret body text',
      });
      final f = await failure(() => transport.send(chatRef,
          const OutgoingMessage(clientMsgId: 'c', body: 'secret body text')));
      expect(f.toString(), isNot(contains('secret')));
    });
  });

  group('socket address', () {
    test('https becomes wss with no credential in it', () {
      final uri = chatSocketUri('https://api.example.org')!;
      expect(uri.toString(), 'wss://api.example.org/v1/chat/ws');
      expect(uri.hasQuery, isFalse);
      expect(uri.userInfo, isEmpty);
    });

    test('a path prefix and a port are kept', () {
      expect(chatSocketUri('https://h.example:8443/api/')!.toString(),
          'wss://h.example:8443/api/v1/chat/ws');
    });

    test('loopback http (debug builds) becomes ws; other schemes none', () {
      expect(chatSocketUri('http://127.0.0.1:8095')!.toString(),
          'ws://127.0.0.1:8095/v1/chat/ws');
      expect(chatSocketUri(''), isNull);
      expect(chatSocketUri('ftp://example.org'), isNull);
    });
  });
}
