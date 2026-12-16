import 'package:chat_kit/chat_kit.dart';
import 'package:dongino/chat/chat_providers.dart';
import 'package:dongino/core/foreground_tick.dart';
import 'package:dongino/features/events/event_services.dart';
import 'package:dongino/features/events/event_widgets.dart';
import 'package:dongino/files/gallery_seen_store.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/chat.dart';
import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/files.dart';
import '../helpers/groups.dart';
import '../helpers/ledger.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _base = '/v1/groups/g1/events';

Map<String, Object?> _chat(int unread) => {
  'kind': 'event',
  'subject_id': 'e1',
  'rev': 5,
  'last_seq': 5,
  'unread': unread,
  'last_message': null,
};

void main() {
  group('the store', () {
    final old = DateTime.utc(2026, 12, 1);
    final recent = DateTime.utc(2026, 12, 10, 8, 0, 0, 0, 123);

    test('keeps the exact time, per group and only for its user', () async {
      final store = GallerySeenStore(MemoryKeyValueStore());
      await store.write('u1', 'g1', GallerySeen(old, {'e1': recent}));
      await store.write('u1', 'g2', GallerySeen(old));
      final seen = (await store.read('u1', 'g1'))!;
      expect(seen.since, old);
      expect(seen.events, {'e1': recent});
      expect(await store.read('u2', 'g1'), isNull);
      await store.clear();
      expect(await store.read('u1', 'g1'), isNull);
    });

    test('unreadable content reads as nothing', () async {
      for (final raw in ['x', '[]', '{"user":"u1","groups":{"g1":{}}}']) {
        final kv = MemoryKeyValueStore({GallerySeenStore.key: raw});
        expect(await GallerySeenStore(kv).read('u1', 'g1'), isNull);
      }
    });

    test('counts what came after the last look, else after the start', () {
      final seen = GallerySeen(old, {'e1': recent});
      final times = [
        recent.add(const Duration(microseconds: 1)),
        recent,
        old.subtract(const Duration(days: 1)),
      ];
      expect(seen.countNew('e1', times), 1);
      expect(seen.countNew('e2', times), 2);
    });
  });

  testWidgets('new messages and files show on the card and the tabs, and go '
      'once they were seen', (tester) async {
    var unread = 3;
    var chatLists = 0;
    final kv = MemoryKeyValueStore();
    await GallerySeenStore(kv).write(
      chatMeId,
      'g1',
      GallerySeen(DateTime.utc(2026, 12, 1)),
    );
    const times = ['2026-12-10T10:00:00.000002Z', '2026-12-10T09:00:00Z'];
    final fakes = GroupsFakes((r) {
      if (r.method != 'GET') return null;
      if (r.path == '/v1/groups/g1/chats') {
        chatLists++;
        return jsonBody(200, [_chat(unread)]);
      }
      if (r.path.endsWith('/expenses')) {
        return jsonBody(200, {
          'total': 0,
          'expense_count': 0,
          'can_add': true,
          'expenses': <Object>[],
        });
      }
      if (r.path.endsWith('/dong')) return jsonBody(200, eventDongJson());
      if (r.path == _base) {
        return jsonBody(200, [eventSummaryJson(status: 'finalized', recentFiles: times)]);
      }
      if (r.path == '$_base/e1/files') {
        return jsonBody(
          200,
          fileListJson([
            {...fileJson(), 'created_at': times.first},
          ]),
        );
      }
      if (r.path == '$_base/e1') {
        return jsonBody(200, eventJson(status: 'finalized', recentFiles: times));
      }
      return null;
    });
    fakes.kv.data.addAll(kv.data);
    await pumpApp(
      tester,
      overrides: [
        ...fakes.overrides,
        ...FakeTransfers().overrides,
        todayProvider.overrideWithValue(() => DateTime.utc(2026, 11, 25)),
        chatStoreProvider.overrideWithValue(MemoryChatStore()),
      ],
    );

    Finder badge(Finder parent, String text) => find.descendant(
      of: parent,
      matching: find.widgetWithText(NewsBadge, text),
    );
    final card = find.byKey(const Key('event-e1'));
    final chatTab = find.byKey(const Key('tab-chat'));
    final galleryTab = find.byKey(const Key('tab-gallery'));
    expect(badge(card, '۳'), findsOneWidget);
    expect(badge(card, '۲'), findsOneWidget);

    await tapVisible(tester, card);
    expect(badge(chatTab, '۳'), findsOneWidget);
    expect(badge(galleryTab, '۲'), findsOneWidget);

    // The gallery was opened: its badge goes, the chat keeps its own.
    await tapVisible(tester, galleryTab);
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();
    expect(badge(galleryTab, '۲'), findsNothing);
    expect(badge(chatTab, '۳'), findsOneWidget);

    // Read elsewhere: found at the next look, without a touch.
    unread = 0;
    final before = chatLists;
    await tester.pump(ForegroundTick.interval);
    await tester.pumpAndSettle();
    expect(chatLists, before + 1);
    expect(find.byType(NewsBadge), findsNothing);
  });
}
