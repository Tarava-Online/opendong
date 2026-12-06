import 'dart:io';

import 'package:chat_kit/chat_kit.dart';
import 'package:dio/dio.dart' show ResponseBody;
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/chat/chat_providers.dart';
import 'package:dongino/features/chat/event_chat_screen.dart';
import 'package:dongino/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/chat.dart';
import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

const _c = '/v1/groups/g1/chats/event/e1';

class _NoSocket implements ChatSocketFactory {
  @override
  Future<ChatSocket> open() => Future<ChatSocket>.error(StateError('offline'));
}

/// One conversation held by the fake server.
class _Server {
  final messages = <Map<String, Object?>>[];
  bool canPost = true;
  bool canModerate = false;
  String? readOnlyReason;
  bool lost = false;
  int _seq = 100;
  final writes = <RecordedRequest>[];

  Map<String, Object?> mine(String body, {String? replyTo, String? id}) {
    final seq = ++_seq;
    Object? preview;
    if (replyTo != null) {
      final t = messages.firstWhere((m) => m['id'] == replyTo);
      preview = {
        'message_id': replyTo,
        'seq': t['seq'],
        'state': 'visible',
        'sender': t['sender'],
        'excerpt': t['body'],
      };
    }
    return chatMessageJson(
      id: id ?? 'm$seq',
      seq: seq,
      rev: seq,
      clientMsgId: 'c$seq',
      sender: chatSenderJson(id: chatMeId, name: 'علی'),
      body: body,
      replyTo: preview,
    );
  }

  ResponseBody handle(RecordedRequest r) {
    if (!r.path.startsWith(_c)) return jsonBody(204, null);
    if (lost) return errorBody(404, 'not_found');
    final rest = r.path.substring(_c.length);
    if (r.method != 'GET') writes.add(r);
    switch ((r.method, rest)) {
      case ('GET', ''):
        return jsonBody(
          200,
          chatStateJson(
            canPost: canPost,
            canModerate: canModerate,
            readOnlyReason: readOnlyReason,
            lastSeq: messages.isEmpty ? 0 : _seq,
            rev: _seq,
          ),
        );
      case ('GET', '/messages'):
        return jsonBody(200, chatPageJson(messages, rev: _seq));
      case ('GET', '/members'):
        return jsonBody(200, chatMembersJson());
      case ('GET', '/changes'):
        return jsonBody(200, chatChangesJson(rev: _seq));
      case ('POST', '/messages'):
        final body = r.body! as Map;
        final m = chatMessageJson(
          id: 'new${messages.length}',
          seq: ++_seq,
          rev: _seq,
          clientMsgId: body['client_msg_id']! as String,
          sender: chatSenderJson(id: chatMeId, name: 'علی'),
          body: body['body']! as String,
          replyTo: body['reply_to_id'] == null
              ? null
              : {
                  'message_id': body['reply_to_id'],
                  'seq': 1,
                  'state': 'visible',
                  'sender': chatSenderJson(),
                  'excerpt': 'متن اصلی',
                },
        );
        messages.add(m);
        return jsonBody(201, m);
      case ('PUT', '/read'):
        return jsonBody(200, {
          'my_read_seq': _seq,
          'others_read_seq': 0,
          'unread': 0,
        });
    }
    if (r.method == 'DELETE' && rest.startsWith('/messages/')) {
      final id = rest.substring('/messages/'.length);
      final i = messages.indexWhere((m) => m['id'] == id);
      final old = messages[i];
      messages[i] = chatMessageJson(
        id: id,
        seq: old['seq']! as int,
        rev: ++_seq,
        clientMsgId: old['client_msg_id']! as String,
        sender: old['sender']! as Map<String, Object?>,
        deleted: true,
      );
      return jsonBody(200, messages[i]);
    }
    return jsonBody(204, null);
  }
}

Future<void> _open(
  WidgetTester tester,
  _Server server, {
  Brightness brightness = Brightness.light,
  String? title = 'سفر شمال',
}) async {
  final adapter = FakeAdapter((r) => server.handle(r));
  await pumpScreen(
    tester,
    EventChatScreen(eventId: 'e1', title: title),
    brightness: brightness,
    overrides: [
      ...fakeBackendOverrides(adapter),
      authControllerProvider.overrideWith(SignedInAuthController.new),
      chatSocketFactoryProvider.overrideWithValue(_NoSocket()),
      // Widget tests run without real I/O: the encrypted store has its own tests.
      chatStoreProvider.overrideWithValue(MemoryChatStore()),
    ],
  );
  await tester.pump(const Duration(milliseconds: 100));
  await tester.pumpAndSettle();
}

/// Disposes the screen so the controller's timers are cancelled.
Future<void> _close(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(seconds: 1));
}

Future<void> _longPress(WidgetTester tester, String text) async {
  await tester.longPress(find.text(text));
  await tester.pumpAndSettle();
}

Future<void> _pickAction(WidgetTester tester, String label) async {
  await tester.tap(find.text(label));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('shows the event name, the messages and the member count, RTL',
      (tester) async {
    final server = _Server()
      ..messages.add(chatMessageJson(body: 'چای آماده است', seq: 1));
    await _open(tester, server);
    expect(find.text('سفر شمال'), findsOneWidget);
    expect(find.text('چای آماده است'), findsOneWidget);
    expect(find.text('سارا'), findsWidgets);
    expect(find.text('۲ عضو'), findsOneWidget);
    expect(Directionality.of(tester.element(find.byType(ChatView))),
        TextDirection.rtl);
    // Persian strings from the ARB files.
    expect(find.text('پیامی بنویسید...'), findsOneWidget);
    await _close(tester);
  });

  testWidgets('empty conversation shows the Persian empty state',
      (tester) async {
    await _open(tester, _Server());
    expect(find.byKey(const Key('chat-empty')), findsOneWidget);
    expect(find.text('هنوز پیامی نیست. اولین پیام را شما بفرستید.'),
        findsOneWidget);
    await _close(tester);
  });

  testWidgets('sends a message', (tester) async {
    final server = _Server();
    await _open(tester, server);
    await tester.enterText(find.byKey(const Key('composer-field')), 'سلام همه');
    await tester.pump();
    await tester.tap(find.byKey(const Key('composer-send')));
    await tester.pumpAndSettle();
    final post = server.writes.singleWhere((r) => r.method == 'POST');
    expect(post.path, '$_c/messages');
    expect((post.body! as Map)['body'], 'سلام همه');
    expect((post.body! as Map)['reply_to_id'], isNull);
    expect(find.text('سلام همه'), findsOneWidget);
    // The field was cleared.
    expect(tester.widget<TextField>(find.byKey(const Key('composer-field')))
        .controller!.text, isEmpty);
    await _close(tester);
  });

  testWidgets('replies to a message', (tester) async {
    final server = _Server()
      ..messages.add(chatMessageJson(id: 'm1', body: 'متن اصلی', seq: 1));
    await _open(tester, server);
    await _longPress(tester, 'متن اصلی');
    await _pickAction(tester, 'پاسخ');
    expect(find.byKey(const Key('composer-context')), findsOneWidget);
    expect(find.text('پاسخ به سارا'), findsOneWidget);
    await tester.enterText(find.byKey(const Key('composer-field')), 'موافقم');
    await tester.pump();
    await tester.tap(find.byKey(const Key('composer-send')));
    await tester.pumpAndSettle();
    final post = server.writes.singleWhere((r) => r.method == 'POST');
    expect((post.body! as Map)['reply_to_id'], 'm1');
    expect(find.byKey(const Key('reply-preview')), findsOneWidget);
    await _close(tester);
  });

  testWidgets('deletes an own message for everyone and keeps no text',
      (tester) async {
    final server = _Server()
      ..messages.add(chatMessageJson(
        id: 'mine1',
        seq: 1,
        body: 'پیام خصوصی من',
        sender: chatSenderJson(id: chatMeId, name: 'علی'),
      ));
    await _open(tester, server);
    expect(find.text('پیام خصوصی من'), findsOneWidget);
    await _longPress(tester, 'پیام خصوصی من');
    await _pickAction(tester, 'حذف برای همه');
    // Confirmation dialog.
    expect(find.text('این پیام برای همه حذف شود؟'), findsOneWidget);
    await tester.tap(find.text('حذف برای همه').last);
    await tester.pumpAndSettle();
    expect(server.writes.where((r) => r.method == 'DELETE'), hasLength(1));
    expect(find.text('پیام خصوصی من'), findsNothing);
    expect(find.text('این پیام حذف شده است'), findsOneWidget);
    await _close(tester);
  });

  testWidgets('a tombstone from the server shows only the marker',
      (tester) async {
    final server = _Server()
      ..messages.add(chatMessageJson(id: 'gone', seq: 1, deleted: true))
      ..messages.add(chatMessageJson(id: 'm2', seq: 2, body: 'زنده'));
    await _open(tester, server);
    expect(find.text('این پیام حذف شده است'), findsOneWidget);
    expect(find.text('زنده'), findsOneWidget);
    await _close(tester);
  });

  testWidgets('a reply to a hidden or deleted message shows only the masked '
      'label, never an excerpt', (tester) async {
    final server = _Server()
      ..messages.add(chatMessageJson(
        id: 'a',
        seq: 5,
        body: 'پاسخ اول',
        replyTo: {
          'message_id': 'x1',
          'seq': 1,
          'state': 'hidden',
          'sender': null,
          'excerpt': 'EXCERPT-HIDDEN',
        },
      ))
      ..messages.add(chatMessageJson(
        id: 'b',
        seq: 6,
        body: 'پاسخ دوم',
        replyTo: {
          'message_id': 'x2',
          'seq': 2,
          'state': 'deleted',
          'sender': chatSenderJson(id: 'u3', name: 'رضا'),
          'excerpt': 'EXCERPT-DELETED',
        },
      ));
    await _open(tester, server);
    expect(find.textContaining('EXCERPT'), findsNothing);
    expect(find.text('پیام پنهان شده'), findsOneWidget);
    expect(find.text('این پیام حذف شده است'), findsOneWidget);
    await _close(tester);
  });

  testWidgets('a deleted account keeps its name, struck through, with a '
      'label', (tester) async {
    final server = _Server()
      ..messages.add(chatMessageJson(
        seq: 1,
        body: 'از حساب قدیمی',
        sender: chatSenderJson(id: null, name: 'مینا', deleted: true),
      ));
    await _open(tester, server);
    final name = tester.widget<Text>(find.byKey(const Key('deleted-sender-name')));
    expect(name.data, 'مینا');
    expect(name.style!.decoration, TextDecoration.lineThrough);
    expect(
      find.byWidgetPredicate(
          (w) => w is Icon && w.semanticLabel == 'حساب حذف‌شده'),
      findsOneWidget,
    );
    // Nobody can reply to or react on it from the menu.
    await _longPress(tester, 'از حساب قدیمی');
    expect(find.text('پاسخ'), findsNothing);
    await _close(tester);
  });

  testWidgets('a cancelled event shows the read-only banner, no field',
      (tester) async {
    final server = _Server()
      ..canPost = false
      ..readOnlyReason = 'cancelled'
      ..messages.add(chatMessageJson(body: 'قدیمی'));
    await _open(tester, server);
    expect(find.byKey(const Key('composer-readonly')), findsOneWidget);
    expect(find.text('این دورهمی لغو شده و فقط می‌توانید پیام‌ها را بخوانید.'),
        findsOneWidget);
    expect(find.byKey(const Key('composer-field')), findsNothing);
    expect(find.text('قدیمی'), findsOneWidget);
    await _close(tester);
  });

  testWidgets('a draft event shows its own read-only reason', (tester) async {
    final server = _Server()
      ..canPost = false
      ..readOnlyReason = 'draft';
    await _open(tester, server);
    expect(find.text('تا وقتی دورهمی منتشر نشده، گفت‌وگو بسته است.'),
        findsOneWidget);
    await _close(tester);
  });

  testWidgets('without access nothing about the event is shown',
      (tester) async {
    final server = _Server()..lost = true;
    await _open(tester, server, title: 'سفر شمال');
    expect(find.byKey(const Key('chat-lost')), findsOneWidget);
    expect(find.text('یافت نشد'), findsOneWidget);
    expect(find.text('سفر شمال'), findsNothing);
    expect(find.byKey(const Key('chat-members-subtitle')), findsNothing);
    expect(find.byKey(const Key('composer-field')), findsNothing);
    await _close(tester);
  });

  testWidgets('focus stays in the field when the keyboard opens',
      (tester) async {
    final server = _Server()..messages.add(chatMessageJson(body: 'سلام'));
    await _open(tester, server);
    await tester.tap(find.byKey(const Key('composer-field')));
    await tester.pump();
    final focus = tester.widget<EditableText>(find.byType(EditableText)).focusNode;
    expect(focus.hasFocus, isTrue);

    tester.view.viewInsets = const FakeViewPadding(bottom: 900);
    addTearDown(tester.view.resetViewInsets);
    await tester.pumpAndSettle();
    expect(focus.hasFocus, isTrue);
    // 900 physical px = 300 logical: the field is above the keyboard.
    final bottom = tester.getRect(find.byKey(const Key('composer-field'))).bottom;
    expect(bottom, lessThanOrEqualTo(720 - 300));

    tester.view.resetViewInsets();
    await tester.pumpAndSettle();
    expect(focus.hasFocus, isTrue);
    await _close(tester);
  });

  testWidgets('dark mode uses the dark scheme', (tester) async {
    final server = _Server()
      ..messages.add(chatMessageJson(
        body: 'پیام من',
        sender: chatSenderJson(id: chatMeId, name: 'علی'),
      ));
    await _open(tester, server, brightness: Brightness.dark);
    final ctx = tester.element(find.byType(ChatView));
    expect(Theme.of(ctx).brightness, Brightness.dark);
    final bubble = tester.widget<DecoratedBox>(
      find
          .ancestor(
            of: find.text('پیام من'),
            matching: find.byWidgetPredicate(
              (w) => w is DecoratedBox && w.decoration is BoxDecoration &&
                  (w.decoration as BoxDecoration).color != null,
            ),
          )
          .first,
    );
    expect((bubble.decoration as BoxDecoration).color,
        AppTheme.dark.colorScheme.primary);
    await _close(tester);
  });

  testWidgets('the privacy text is one tap away', (tester) async {
    await _open(tester, _Server());
    await tester.tap(find.byKey(const Key('chat-privacy')));
    await tester.pumpAndSettle();
    expect(find.text('حریم خصوصی گفت‌وگو'), findsWidgets);
    expect(find.textContaining('رمزنگاری سرتاسری ندارند'), findsOneWidget);
    await tester.tap(find.text('متوجه شدم'));
    await tester.pumpAndSettle();
    await _close(tester);
  });

  test('the app side of the chat never logs or prints', () {
    final files = [
      ...Directory('lib/chat').listSync(),
      ...Directory('lib/features/chat').listSync(),
    ].whereType<File>().where((f) => f.path.endsWith('.dart'));
    expect(files, isNotEmpty);
    final logging = RegExp(r'\b(print|debugPrint|developer\.log|log)\s*\(');
    for (final f in files) {
      expect(logging.hasMatch(f.readAsStringSync()), isFalse, reason: f.path);
    }
  });
}
