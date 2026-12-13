import 'package:chat_kit/chat_kit.dart';
import 'package:dongino/chat/chat_providers.dart';
import 'package:dongino/features/events/event_services.dart';
import 'package:dongino/features/chat/event_chat_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/chat.dart';
import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/ledger.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _base = '/v1/groups/g1/events';

class _NoSocket implements ChatSocketFactory {
  @override
  Future<ChatSocket> open() => Future<ChatSocket>.error(StateError('offline'));
}

void main() {
  testWidgets('the chat tab of an event is enabled and opens the chat',
      (tester) async {
    final fakes = GroupsFakes((r) {
      if (r.method == 'GET' && r.path.endsWith('/expenses')) {
        return jsonBody(200, {
          'total': 0,
          'expense_count': 0,
          'can_add': true,
          'expenses': <Object>[],
        });
      }
      if (r.method == 'GET' && r.path.endsWith('/dong')) {
        return jsonBody(200, eventDongJson());
      }
      if (r.method == 'GET' && r.path == _base) {
        return jsonBody(200, [eventJson(status: 'finalized')]);
      }
      if (r.method == 'GET' && r.path.startsWith('$_base/')) {
        return jsonBody(200, eventJson(status: 'finalized'));
      }
      if (r.path.startsWith('/v1/groups/g1/chats/event/e1')) {
        final rest = r.path.substring('/v1/groups/g1/chats/event/e1'.length);
        return switch (rest) {
          '' => jsonBody(200, chatStateJson(lastSeq: 0, rev: 0)),
          '/messages' => jsonBody(200, chatPageJson([], rev: 0)),
          '/members' => jsonBody(200, chatMembersJson()),
          '/changes' => jsonBody(200, chatChangesJson(rev: 0)),
          _ => jsonBody(204, null),
        };
      }
      return null;
    });
    await pumpApp(
      tester,
      overrides: [
        ...fakes.overrides,
        // Before the event starts, as in the other event screen tests.
        todayProvider.overrideWithValue(() => DateTime.utc(2026, 11, 25)),
        chatSocketFactoryProvider.overrideWithValue(_NoSocket()),
        // Widget tests run without real I/O: the encrypted store has its own tests.
        chatStoreProvider.overrideWithValue(MemoryChatStore()),
      ],
    );
    await tapVisible(tester, find.byKey(const Key('event-e1')));

    // Enabled, and no "coming soon" note under it.
    final tab = find.byKey(const Key('tab-chat'));
    expect(tab, findsOneWidget);
    expect(tester.widget<InkWell>(tab).onTap, isNotNull);
    expect(
      find.descendant(of: tab, matching: find.text('به‌زودی')),
      findsNothing,
    );
    // The gallery (shared files) is enabled too.
    expect(tester.widget<InkWell>(find.byKey(const Key('tab-gallery'))).onTap,
        isNotNull);

    await tester.tap(tab);
    await tester.pumpAndSettle();
    expect(find.byType(EventChatScreen), findsOneWidget);
    expect(find.byType(ChatView), findsOneWidget);
    expect(find.text('کوه توچال'), findsOneWidget);

    // Back to the hub.
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();
    expect(find.byType(EventChatScreen), findsNothing);
    expect(find.byKey(const Key('tab-chat')), findsOneWidget);
  });
}
