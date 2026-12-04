import 'package:chat_kit/chat_kit.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../support/fakes.dart';
import '../support/harness.dart';

Widget wrap(Widget child, {TextDirection dir = TextDirection.ltr}) => MaterialApp(
      home: Directionality(
          textDirection: dir, child: Scaffold(body: child)),
    );

Future<ChatController> openIn(
    WidgetTester t, Harness h, ConversationState st, List<ChatMessage> msgs,
    {bool hasMore = false}) async {
  late ChatController c;
  await t.runAsync(() async {
    c = await h.open(st, msgs, hasMore: hasMore);
  });
  addTearDown(c.dispose);
  return c;
}

Future<void> flush(WidgetTester t) async {
  await t.runAsync(settle);
  await t.pump();
  await t.pump();
}

class _FaStrings extends DefaultChatStrings {
  const _FaStrings();
  @override
  String get messageDeleted => 'این پیام حذف شد';
  @override
  String get composerHint => 'پیام';
}

void main() {
  group('bubbles', () {
    testWidgets('own and other bubbles: sender name, time, ticks, edited label',
        (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 2, my: 2, others: 2), [
        msg('o', 1, 1, sender: 'u1', senderName: 'Sara', body: 'from sara'),
        msg('m', 2, 2,
            sender: me,
            senderName: 'Me',
            body: 'from me',
            editedAt: DateTime.utc(2026, 12, 4, 12)),
      ]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.text('from sara'), findsOneWidget);
      expect(find.text('Sara'), findsOneWidget);
      expect(find.text('Me'), findsNothing, reason: 'no name on own bubbles');
      expect(find.byKey(const Key('edited-label')), findsOneWidget);
      expect(find.byKey(const Key('tick-seen')), findsOneWidget);
      // Own bubble sits at the end (right in LTR).
      final own = t.getCenter(find.byKey(const Key('bubble-m'))).dx;
      final other = t.getCenter(find.byKey(const Key('bubble-o'))).dx;
      expect(own, greaterThan(other));
    });

    testWidgets('RTL: own bubble at the left, text with ZWNJ and an emoji',
        (t) async {
      final h = Harness();
      const fa = 'می‌آیی؟ \u{1F389}';
      final c = await openIn(t, h, state(rev: 5, lastSeq: 2, my: 2), [
        msg('o', 1, 1, body: fa),
        msg('m', 2, 2, sender: me, body: fa),
      ]);
      await t.pumpWidget(wrap(ChatView(controller: c), dir: TextDirection.rtl));
      final own = t.getCenter(find.byKey(const Key('bubble-m'))).dx;
      final other = t.getCenter(find.byKey(const Key('bubble-o'))).dx;
      expect(own, lessThan(other));
      expect(find.text(fa), findsNWidgets(2));
    });

    testWidgets('a tombstone shows the marker and no text', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1),
          [msg('a', 1, 5, tombstone: true)]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.byKey(const Key('tombstone-text')), findsOneWidget);
      expect(find.text('This message was deleted'), findsOneWidget);
      expect(find.textContaining('body'), findsNothing);
    });

    testWidgets('a deleted sender is struck through with a marker', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1),
          [msg('a', 1, 5, senderDeleted: true, senderName: 'Reza')]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      final name = t.widget<Text>(find.byKey(const Key('deleted-sender-name')));
      expect(name.data, 'Reza');
      expect(name.style!.decoration, TextDecoration.lineThrough);
      expect(find.byIcon(Icons.person_off_outlined), findsOneWidget);
    });

    testWidgets('mentions are highlighted', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1), [
        msg('a', 1, 5,
            body: '\u{1F389} @Ali hello',
            mentions: const [Mention(userId: 'u2', offset: 2, length: 4)]),
      ]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      TextSpan? hit;
      t.widgetList<RichText>(find.byType(RichText)).forEach((rt) {
        rt.text.visitChildren((s) {
          if (s is TextSpan && s.text == '@Ali') hit = s;
          return true;
        });
      });
      expect(hit, isNotNull);
      expect(hit!.style!.fontWeight, FontWeight.w600);
    });

    testWidgets('reactions row: known keys only, tap toggles through the transport',
        (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1), [
        msg('a', 1, 5, reactions: const [
          Reaction(reaction: 'thumbs_up', count: 2, userIds: ['u2', 'u3']),
          Reaction(reaction: 'from_the_future', count: 1, userIds: ['u2']),
        ]),
      ]);
      h.transport.onReaction = (id, key, on) async => msg('a', 1, 6);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.text('\u{1F44D} 2'), findsOneWidget);
      expect(find.byKey(const Key('reaction-from_the_future')), findsNothing);
      await t.tap(find.byKey(const Key('reaction-thumbs_up')));
      await flush(t);
      expect(h.transport.calls, contains('react:a:thumbs_up:true'));
    });

    testWidgets('reply preview: visible excerpt, deleted and hidden markers',
        (t) async {
      final h = Harness();
      const sender = ChatSender(userId: 'u1', name: 'Sara');
      final c = await openIn(t, h, state(rev: 5, lastSeq: 4, my: 4), [
        msg('r1', 2, 2,
            replyTo: const ReplyPreview(
                messageId: 'x', seq: 1, state: ReplyState.visible,
                sender: sender, excerpt: 'quoted words')),
        msg('r2', 3, 3,
            replyTo: const ReplyPreview(
                messageId: 'y', seq: 1, state: ReplyState.deleted, sender: sender)),
        msg('r3', 4, 4,
            replyTo: const ReplyPreview(
                messageId: 'z', seq: 1, state: ReplyState.hidden)),
      ]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.text('quoted words'), findsOneWidget);
      expect(find.text('This message was deleted'), findsOneWidget);
      expect(find.text('Message hidden'), findsOneWidget);
    });

    testWidgets('a failed message shows the error with retry and discard',
        (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      h.transport.onSend = (m) async => throw const ChatFailure(
          status: 400, code: ChatErrorCode.invalidMessage);
      await t.runAsync(() async {
        await c.send('rejected text');
        await settle();
      });
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.text('rejected text'), findsOneWidget);
      expect(find.byKey(const Key('tick-failed')), findsOneWidget);
      expect(find.text('This message is not allowed'), findsOneWidget);
      h.transport.onSend = (m) async => msg('s', 2, 6,
          sender: me, clientMsgId: m.clientMsgId, body: m.body);
      await t.tap(find.byKey(const Key('outbox-retry')));
      await flush(t);
      expect(c.outbox, isEmpty);
      expect(find.byKey(const Key('outbox-retry')), findsNothing);
    });

    testWidgets('a pending message shows the clock', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      h.transport.onSend = (m) async => throw const ChatFailure.offline();
      await t.runAsync(() async {
        await c.send('queued');
        await settle();
      });
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.byKey(const Key('tick-pending')), findsOneWidget);
      expect(find.text('Sending'), findsOneWidget);
    });
  });

  group('states', () {
    testWidgets('loading, empty and error', (t) async {
      final h = Harness();
      final loading = h.make(); // never opened
      addTearDown(loading.dispose);
      await t.pumpWidget(wrap(ChatView(controller: loading)));
      expect(find.byKey(const Key('chat-loading')), findsOneWidget);

      final h2 = Harness();
      final empty = await openIn(t, h2, state(rev: 0), const []);
      await t.pumpWidget(wrap(ChatView(controller: empty)));
      expect(find.byKey(const Key('chat-empty')), findsOneWidget);
      expect(find.text('No messages yet'), findsOneWidget);

      final h3 = Harness();
      h3.transport.onState = () async => throw const ChatFailure.offline();
      late ChatController failing;
      await t.runAsync(() async {
        failing = h3.make();
        await failing.open();
      });
      addTearDown(failing.dispose);
      await t.pumpWidget(wrap(ChatView(controller: failing)));
      expect(find.byKey(const Key('chat-error')), findsOneWidget);
      h3.serve(state(rev: 1, lastSeq: 1), [msg('a', 1, 1)]);
      await t.tap(find.byKey(const Key('chat-error-retry')));
      await flush(t);
      expect(find.byKey(const Key('chat-error')), findsNothing);
      expect(find.text('body a'), findsOneWidget);
    });

    testWidgets('connection banner while the socket is not connected', (t) async {
      final h = Harness(sockets: true);
      h.factory.failNext = true;
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.byKey(const Key('connection-banner')), findsOneWidget);
      expect(find.text('Connecting'), findsOneWidget);
      h.dispose();
    });

    testWidgets('offline banner after a failed catch-up', (t) async {
      final h = Harness();
      await h.store.apply(
          ref,
          ChatStoreBatch()
            ..putMessages.add(msg('a', 1, 5))
            ..meta = const ConversationMeta(syncedRev: 5, lastSeq: 1, canPost: true));
      h.transport.onState = () async => throw const ChatFailure.offline();
      late ChatController c;
      await t.runAsync(() async {
        c = h.make();
        await c.open();
      });
      addTearDown(c.dispose);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.text('Offline'), findsOneWidget);
      expect(find.text('body a'), findsOneWidget, reason: 'the cache is shown');
    });

    testWidgets('pinned bar and typing indicator', (t) async {
      final h = Harness(sockets: true);
      h.transport.onMembers = () async => const [ChatMember(userId: 'u2', name: 'Ali')];
      final a = msg('a', 1, 1, body: 'meet at eight\nsecond line');
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1, pin: pinOf(a)), [a]);
      late FakeSocket s;
      await t.runAsync(() async => s = await h.connect(c));
      s.serverSend({
        't': 'typing', 'group_id': ref.tenantId, 'kind': ref.kind,
        'subject_id': ref.subjectId, 'user_id': 'u2', 'ttl': 5
      });
      await t.runAsync(settle);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.byKey(const Key('pinned-bar')), findsOneWidget);
      expect(find.text('Pinned message'), findsOneWidget);
      expect(find.text('meet at eight'), findsWidgets);
      expect(find.text('Ali is typing'), findsOneWidget);
      h.dispose();
    });

    testWidgets('a lost conversation shows a not-found text', (t) async {
      final h = Harness();
      h.transport.onState = () async =>
          throw const ChatFailure(status: 404, code: ChatErrorCode.notFound);
      late ChatController c;
      await t.runAsync(() async {
        c = h.make();
        await c.open();
      });
      addTearDown(c.dispose);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.byKey(const Key('chat-lost')), findsOneWidget);
    });
  });

  group('list behaviour', () {
    List<ChatMessage> many(int n, {String sender = 'u1'}) => [
          for (var i = 1; i <= n; i++)
            msg('m$i', i, i, sender: sender, body: 'message number $i')
        ];

    testWidgets('date separators and the unread divider', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 3, my: 1, unread: 2), [
        msg('a', 1, 1),
        msg('b', 2, 2, sender: 'u2', senderName: 'Ali'),
        msg('c', 3, 3, sender: 'u2', senderName: 'Ali'),
      ]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.byKey(const Key('date-separator')), findsOneWidget);
      expect(find.byKey(const Key('unread-divider')), findsOneWidget);
      expect(find.textContaining('Unread messages (2)'), findsOneWidget);
    });

    testWidgets('scroll-to-bottom button with the unread count', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 40, my: 30, unread: 10),
          many(40));
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(find.byKey(const Key('jump-to-latest')), findsNothing);
      await t.drag(find.byKey(const Key('chat-list')), const Offset(0, 500));
      await t.pump();
      expect(find.byKey(const Key('jump-to-latest')), findsOneWidget);
      expect(find.text('10'), findsOneWidget);
      await t.tap(find.byKey(const Key('jump-to-latest')));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('jump-to-latest')), findsNothing);
    });

    testWidgets('scrolling up pages the history', (t) async {
      final h = Harness();
      final c = await openIn(
          t, h, state(rev: 50, lastSeq: 80, my: 80), many(80).sublist(40),
          hasMore: true);
      h.transport.onMessages = (before, limit) async => MessagePage(
          messages: [
            for (var i = 21; i <= 40; i++) msg('m$i', i, i, body: 'older $i')
          ],
          hasMore: false,
          rev: 50);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      for (var i = 0; i < 12; i++) {
        await t.drag(find.byKey(const Key('chat-list')), const Offset(0, 600));
        await t.pump();
      }
      await flush(t);
      expect(h.transport.calls.where((x) => x.startsWith('messages:41')), isNotEmpty);
      expect(c.messages.first.seq, 21);
    });

    testWidgets('at the bottom the newest seq is reported as read', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 3, my: 0, unread: 3),
          many(3, sender: 'u2'));
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.pump();
      h.clock.advance(const Duration(seconds: 1));
      await flush(t);
      expect(h.transport.calls, contains('read:3'));
    });
  });

  group('composer', () {
    testWidgets('type and send: queued, field cleared, transport called', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      h.transport.onSend = (m) async => msg('s', 2, 6,
          sender: me, clientMsgId: m.clientMsgId, body: m.body);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      expect(t.widget<IconButton>(find.byKey(const Key('composer-send'))).onPressed,
          isNull, reason: 'disabled while empty');
      await t.enterText(find.byKey(const Key('composer-field')), 'hello chat');
      await t.pump();
      await t.tap(find.byKey(const Key('composer-send')));
      await flush(t);
      expect(h.transport.sent.single.body, 'hello chat');
      expect(t.widget<TextField>(find.byKey(const Key('composer-field'))).controller!.text,
          isEmpty);
      expect(find.text('hello chat'), findsOneWidget);
    });

    testWidgets('multi-line text is kept', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.enterText(find.byKey(const Key('composer-field')), 'line one\nline two');
      await t.pump();
      final field = t.widget<TextField>(find.byKey(const Key('composer-field')));
      expect(field.maxLines, greaterThan(1));
      expect(field.controller!.text, 'line one\nline two');
    });

    testWidgets('read-only (cancelled and draft): a reason instead of a field',
        (t) async {
      for (final (reason, text) in [
        ('cancelled', 'This event is cancelled; the chat is read-only.'),
        ('draft', 'The chat opens when the event is published.'),
      ]) {
        final h = Harness();
        final c = await openIn(
            t,
            h,
            state(rev: 5, lastSeq: 1, my: 1, canPost: false, readOnly: reason),
            [msg('a', 1, 5)]);
        await t.pumpWidget(wrap(ChatView(controller: c)));
        expect(find.byKey(const Key('composer-readonly')), findsOneWidget);
        expect(find.text(text), findsOneWidget);
        expect(find.byKey(const Key('composer-field')), findsNothing);
        expect(find.byKey(const Key('composer-send')), findsNothing);
      }
    });

    testWidgets('the mention picker is fed by members and inserts @name',
        (t) async {
      final h = Harness();
      h.transport.onMembers = () async => const [
            ChatMember(userId: 'u2', name: 'Ali'),
            ChatMember(userId: 'u3', name: 'Reza'),
            ChatMember(userId: me, name: 'Me'),
          ];
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      h.transport.onSend = (m) async => msg('s', 2, 6,
          sender: me, clientMsgId: m.clientMsgId, body: m.body);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.enterText(find.byKey(const Key('composer-field')), 'hi @al');
      await t.pump();
      expect(find.byKey(const Key('mention-picker')), findsOneWidget);
      expect(find.byKey(const Key('mention-u2')), findsOneWidget);
      expect(find.byKey(const Key('mention-u3')), findsNothing);
      expect(find.byKey(const Key('mention-$me')), findsNothing);
      await t.tap(find.byKey(const Key('mention-u2')));
      await t.pump();
      await t.tap(find.byKey(const Key('composer-send')));
      await flush(t);
      final sent = h.transport.sent.single;
      expect(sent.body, 'hi @Ali ');
      expect(sent.mentions.single.userId, 'u2');
      expect(sent.mentions.single.offset, 3);
      expect(sent.mentions.single.length, 4);
    });

    testWidgets('keyboard insets change without dropping focus', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.tap(find.byKey(const Key('composer-field')));
      await t.pump();
      EditableText editable() => t.widget<EditableText>(find.byType(EditableText));
      expect(editable().focusNode.hasFocus, isTrue);
      addTearDown(t.view.reset);
      t.view.viewInsets = const FakeViewPadding(bottom: 300);
      await t.pump();
      expect(editable().focusNode.hasFocus, isTrue,
          reason: 'the keyboard opening must not drop focus');
      await t.enterText(find.byKey(const Key('composer-field')), 'still here');
      t.view.viewInsets = FakeViewPadding.zero;
      await t.pump();
      expect(editable().focusNode.hasFocus, isTrue);
      expect(editable().controller.text, 'still here');
    });

    testWidgets('the attachment slot renders nothing yet', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('a', 1, 5)]);
      final composer = ChatComposerController();
      addTearDown(composer.dispose);
      final w = ChatComposer(chat: c, composer: composer);
      expect(w.attachmentSlot, isA<SizedBox>());
      expect((w.attachmentSlot as SizedBox).child, isNull);
    });
  });

  group('action sheet', () {
    testWidgets('own message: reply, react, edit, copy, delete both ways',
        (t) async {
      final h = Harness();
      final mine = msg('m', 1, 5,
          sender: me, senderName: 'Me', createdAt: h.clock.now());
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [mine]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-m')));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('action-reply')), findsOneWidget);
      expect(find.byKey(const Key('action-edit')), findsOneWidget);
      expect(find.byKey(const Key('action-copy')), findsOneWidget);
      expect(find.byKey(const Key('action-delete-me')), findsOneWidget);
      expect(find.byKey(const Key('action-delete-all')), findsOneWidget);
      expect(find.byKey(const Key('action-pin')), findsNothing, reason: 'not a moderator');
      for (final k in chatReactionKeys) {
        expect(find.byKey(Key('react-$k')), findsOneWidget);
      }
    });

    testWidgets("someone else's message: no edit, no delete for everyone",
        (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [msg('o', 1, 5)]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-o')));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('action-edit')), findsNothing);
      expect(find.byKey(const Key('action-delete-all')), findsNothing);
      expect(find.byKey(const Key('action-delete-me')), findsOneWidget);
    });

    testWidgets('a moderator sees pin and unpin, and delete for everyone',
        (t) async {
      final h = Harness();
      final a = msg('o', 1, 5);
      final c = await openIn(
          t, h, state(rev: 5, lastSeq: 1, my: 1, canModerate: true), [a]);
      h.transport.onPin = (id) async => state(rev: 6, lastSeq: 1, canModerate: true, pin: pinOf(a));
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-o')));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('action-delete-all')), findsOneWidget);
      await t.tap(find.byKey(const Key('action-pin')));
      await t.pumpAndSettle();
      await t.runAsync(settle);
      await t.pump();
      expect(h.transport.calls, contains('pin:o'));
      expect(find.byKey(const Key('pinned-bar')), findsOneWidget);
      await t.longPress(find.byKey(const Key('bubble-o')));
      await t.pumpAndSettle();
      expect(find.text('Unpin'), findsOneWidget);
    });

    testWidgets('delete for everyone asks first, then calls the transport',
        (t) async {
      final h = Harness();
      final mine = msg('m', 1, 5, sender: me, body: 'bye');
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [mine]);
      h.transport.onDelete = (id) async => msg('m', 1, 9, tombstone: true, sender: me);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-m')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const Key('action-delete-all')));
      await t.pumpAndSettle();
      expect(find.text('Delete this message for everyone?'), findsOneWidget);
      await t.tap(find.byKey(const Key('confirm-no')));
      await t.pumpAndSettle();
      expect(h.transport.calls.where((x) => x.startsWith('delete')), isEmpty);
      await t.longPress(find.byKey(const Key('bubble-m')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const Key('action-delete-all')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const Key('confirm-yes')));
      await flush(t);
      expect(h.transport.calls, contains('delete:m'));
      expect(find.byKey(const Key('tombstone-text')), findsOneWidget);
      expect(find.text('bye'), findsNothing);
    });

    testWidgets('reply puts the target into the composer bar', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1),
          [msg('o', 1, 5, senderName: 'Sara')]);
      h.transport.onSend = (m) async {
        expect(m.replyToId, 'o');
        return msg('s', 2, 6, sender: me, clientMsgId: m.clientMsgId, body: m.body);
      };
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-o')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const Key('action-reply')));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('composer-context')), findsOneWidget);
      expect(find.text('Replying to Sara'), findsOneWidget);
      await t.enterText(find.byKey(const Key('composer-field')), 'ok');
      await t.pump();
      await t.tap(find.byKey(const Key('composer-send')));
      await flush(t);
      expect(h.transport.sent.single.replyToId, 'o');
      expect(find.byKey(const Key('composer-context')), findsNothing);
    });

    testWidgets('edit loads the text and sends the edit', (t) async {
      final h = Harness();
      final mine = msg('m', 1, 5, sender: me, body: 'typo', createdAt: h.clock.now());
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1), [mine]);
      h.transport.onEdit = (id, body, mentions) async =>
          msg('m', 1, 7, sender: me, body: body, editedAt: DateTime.utc(2026, 12, 4, 13));
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-m')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const Key('action-edit')));
      await t.pumpAndSettle();
      expect(find.text('Editing message'), findsOneWidget);
      expect(t.widget<TextField>(find.byKey(const Key('composer-field'))).controller!.text,
          'typo');
      await t.enterText(find.byKey(const Key('composer-field')), 'fixed');
      await t.pump();
      await t.tap(find.byKey(const Key('composer-send')));
      await flush(t);
      expect(find.text('fixed'), findsOneWidget);
      expect(find.byKey(const Key('edited-label')), findsOneWidget);
    });

    testWidgets('copy puts the body on the clipboard', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1),
          [msg('o', 1, 5, body: 'copy me')]);
      String? copied;
      t.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform,
          (call) async {
        if (call.method == 'Clipboard.setData') {
          copied = (call.arguments as Map)['text'] as String?;
        }
        return null;
      });
      addTearDown(() => t.binding.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemChannels.platform, null));
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-o')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const Key('action-copy')));
      await t.pumpAndSettle();
      expect(copied, 'copy me');
    });

    testWidgets('no actions that need posting in a read-only chat', (t) async {
      final h = Harness();
      final c = await openIn(
          t,
          h,
          state(rev: 5, lastSeq: 1, my: 1, canPost: false, readOnly: 'cancelled'),
          [msg('o', 1, 5)]);
      await t.pumpWidget(wrap(ChatView(controller: c)));
      await t.longPress(find.byKey(const Key('bubble-o')));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('action-reply')), findsNothing);
      expect(find.byKey(const Key('reaction-row')), findsNothing);
      expect(find.byKey(const Key('action-delete-me')), findsOneWidget);
    });
  });

  group('strings and theme', () {
    testWidgets('the app supplies its own strings through ChatView', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1),
          [msg('a', 1, 5, tombstone: true)]);
      await t.pumpWidget(wrap(ChatView(controller: c, strings: const _FaStrings())));
      expect(find.text('این پیام حذف شد'), findsOneWidget);
      expect(find.text('This message was deleted'), findsNothing);
      expect(t.widget<TextField>(find.byKey(const Key('composer-field')))
          .decoration!.hintText, 'پیام');
    });

    testWidgets('a custom theme changes the bubble colours', (t) async {
      final h = Harness();
      final c = await openIn(t, h, state(rev: 5, lastSeq: 1, my: 1),
          [msg('m', 1, 5, sender: me)]);
      final base = ChatTheme.fromTheme(ThemeData());
      final custom = ChatTheme(
        ownBubble: Colors.purple, ownText: base.ownText, otherBubble: base.otherBubble,
        otherText: base.otherText, mention: base.mention, tickSent: base.tickSent,
        tickSeen: base.tickSeen, error: base.error, muted: base.muted,
        banner: base.banner, bubbleRadius: 4, chipRadius: 4,
        bodyStyle: base.bodyStyle, senderStyle: base.senderStyle, metaStyle: base.metaStyle,
      );
      await t.pumpWidget(wrap(ChatView(controller: c, theme: custom)));
      final box = t.widget<Container>(find.descendant(
          of: find.byKey(const Key('bubble-m')), matching: find.byType(Container)));
      expect((box.decoration as BoxDecoration).color, Colors.purple);
    });
  });
}
