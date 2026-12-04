import 'package:dongino/api/event_models.dart';
import 'package:dongino/events/event_logic.dart';
import 'package:dongino/features/events/event_services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _base = '/v1/groups/g1/events';
const _menu = 'گزینه‌های دورهمی';

Map<String, Object?> _dong({bool preview = false, String? receivedAt}) => {
  'preview': preview,
  'total': 1000000,
  'participants': [
    {
      'kind': 'attendee',
      'id': 'p1',
      'weight_permille': 1000,
      'bearer_person_id': 'p1',
      'guest_mode': null,
      'share': 400000,
    },
    {
      'kind': 'attendee',
      'id': 'p3',
      'weight_permille': 1000,
      'bearer_person_id': 'p1',
      'guest_mode': null,
      'share': 400000,
    },
    {
      'kind': 'guest',
      'id': 'x1',
      'weight_permille': 1000,
      'bearer_person_id': null,
      'guest_mode': 'self',
      'share': 200000,
    },
  ],
  'bearers': [
    {
      'person_id': 'p1',
      'paid': 1000000,
      'charged': 800000,
      'guest_held': 200000,
      'net': 200000,
    },
  ],
  'guest_dues': [
    {
      'id': 'due1',
      'guest_id': 'x1',
      'creditor_person_id': 'p1',
      'amount': 200000,
      'received_at': receivedAt,
      'can_mark': true,
    },
  ],
};

class _Server {
  _Server({Map<String, Object?>? event, this.handler})
    : event = event ?? eventJson(status: 'finalized', guests: [guestJson()]);

  Map<String, Object?>? event;
  Map<String, Object?> dong = _dong();
  final FakeResponse? handler;

  late final fakes = GroupsFakes((r) {
    final answer = handler?.call(r);
    if (answer != null) return answer;
    final shown = event;
    if (r.method == 'GET' && r.path.endsWith('/expenses')) {
      return jsonBody(200, {
        'total': 0,
        'expense_count': 0,
        'can_add': true,
        'expenses': <Object>[],
      });
    }
    if (r.method == 'GET' && r.path == '$_base/e1/dong') {
      return jsonBody(200, dong);
    }
    if (r.method == 'GET' && r.path == _base) return jsonBody(200, [?shown]);
    if (r.method == 'GET' && r.path.startsWith('$_base/')) {
      return shown == null ? errorBody(404, 'not_found') : jsonBody(200, shown);
    }
    return null;
  });

  Future<void> openEvent(WidgetTester tester) async {
    await pumpApp(
      tester,
      overrides: [
        ...fakes.overrides,
        todayProvider.overrideWithValue(() => DateTime.utc(2026, 11, 25)),
      ],
    );
    await tapVisible(tester, find.byKey(const Key('event-e1')));
  }

  /// The full table is one tap away, on the bar.
  Future<void> openShares(WidgetTester tester) async {
    await openEvent(tester);
    await tapVisible(tester, find.byKey(const Key('dong-bar')));
  }
}

void main() {
  setUpAll(loadAppFonts);

  testWidgets('a finalized event shows everyone\'s share, mine highlighted',
      (tester) async {
    await _Server().openShares(tester);

    expect(find.text('سهم هر نفر'), findsOneWidget);
    expect(find.text('جمع کل: ۱,۰۰۰,۰۰۰ تومان'), findsOneWidget);
    expect(find.text('پیش‌نمایش: دورهمی هنوز نهایی نشده و عددها ممکن است عوض شوند'), findsNothing);
    expect(find.byKey(const Key('dong-p1')), findsOneWidget);
    expect(find.byKey(const Key('dong-x1')), findsOneWidget);
    expect(find.textContaining('مهمان؛ خودش می‌پردازد'), findsOneWidget);
    expect(find.textContaining('پرداخت‌کننده: علی'), findsOneWidget);
    expect(find.textContaining('پرداخته ۱,۰۰۰,۰۰۰ تومان'), findsOneWidget);

    // Only the caller's own row has the highlight colour.
    Color? colourOf(String key) => (tester
            .widget<DecoratedBox>(find.byKey(Key(key)))
            .decoration as BoxDecoration)
        .color;
    expect(colourOf('dong-p1'), isNotNull);
    expect(colourOf('dong-p3'), isNull);
  });

  testWidgets('a scheduled event says its numbers are a preview', (tester) async {
    final server = _Server(event: eventJson());
    server.dong = _dong(preview: true);
    await server.openShares(tester);

    expect(find.text('پیش‌نمایش: دورهمی هنوز نهایی نشده و عددها ممکن است عوض شوند'), findsOneWidget);
  });

  testWidgets('a draft shows no shares', (tester) async {
    final server = _Server(event: eventJson(status: 'draft'));
    await server.openEvent(tester);

    expect(find.text('سهم هر نفر'), findsNothing);
    expect(
      server.fakes.adapter.requests.where((r) => r.path.endsWith('/dong')),
      isEmpty,
    );
  });

  testWidgets('the creditor marks a guest due as received', (tester) async {
    late final _Server server;
    server = _Server(
      handler: (r) {
        if (r.method == 'PUT' && r.path.endsWith('/guest-dues/due1/received')) {
          server.dong = _dong(receivedAt: '2026-11-30T12:00:00Z');
          return jsonBody(200, {
            'id': 'due1',
            'guest_id': 'x1',
            'creditor_person_id': 'p1',
            'amount': 200000,
            'received_at': '2026-11-30T12:00:00Z',
            'can_mark': true,
          });
        }
        return null;
      },
    );
    await server.openShares(tester);

    await tapVisible(tester, find.text('دریافت شد'));

    expect(server.fakes.writes.single.method, 'PUT');
    expect(find.text('دریافت شده'), findsOneWidget);
    expect(find.text('علامت دریافت را بردار'), findsOneWidget);
  });

  group('reopen', () {
    Future<void> reopen(WidgetTester tester) async {
      await tester.tap(find.byTooltip(_menu));
      await tester.pumpAndSettle();
      await tester.tap(find.text('بازگشایی دورهمی'));
      await tester.pumpAndSettle();
      expect(find.textContaining('ثبت‌های حسابداری این دورهمی برگردانده می‌شوند'), findsOneWidget);
      await tester.tap(
        find.descendant(
          of: find.byType(AlertDialog),
          matching: find.widgetWithText(FilledButton, 'بازگشایی دورهمی'),
        ),
      );
      await tester.pumpAndSettle();
    }

    testWidgets('a finalized event is reopened after a confirmation', (tester) async {
      late final _Server server;
      server = _Server(
        handler: (r) {
          if (r.method != 'POST' || r.path != '$_base/e1/reopen') return null;
          server.event = eventJson();
          return jsonBody(200, server.event);
        },
      );
      await server.openEvent(tester);
      expect(find.text('ثابت‌شده'), findsOneWidget);

      await reopen(tester);

      expect(server.fakes.writes.single.path, '$_base/e1/reopen');
      expect(find.text('ثابت‌شده'), findsNothing);
    });

    testWidgets('a refusal is explained and the event stays finalized', (tester) async {
      final server = _Server(
        handler: (r) => r.method == 'POST' && r.path == '$_base/e1/reopen'
            ? errorBody(409, 'fund_insufficient')
            : null,
      );
      await server.openEvent(tester);

      await reopen(tester);

      expect(find.text('موجودی صندوق برای این کار کافی نیست'), findsOneWidget);
      expect(find.text('ثابت‌شده'), findsOneWidget);
    });

    testWidgets('losing sight of the event after a reopen returns to the list', (tester) async {
      late final _Server server;
      server = _Server(
        handler: (r) {
          if (r.method != 'POST' || r.path != '$_base/e1/reopen') return null;
          server.event = null;
          return jsonBody(204, null);
        },
      );
      await server.openEvent(tester);

      await reopen(tester);

      expect(find.byType(NavigationBar), findsOneWidget);
      expect(find.byKey(const Key('event-e1')), findsNothing);
      expect(find.text('دورهمی بازگشایی شد، ولی دیگر اجازه دیدنش را نداری'), findsOneWidget);
    });

    testWidgets('nobody without the right is offered a reopen', (tester) async {
      final server = _Server(
        event: eventJson(status: 'finalized', manage: false),
      );
      await server.openEvent(tester);

      expect(find.byTooltip(_menu), findsNothing);
    });
  });

  test('the menu offers reopen exactly when the capability says so', () {
    expect(
      eventActions(
        EventCapabilities.fromJson(capabilitiesJson('finalized')),
      ),
      [EventAction.reopen, EventAction.cover],
    );
    expect(
      eventActions(
        EventCapabilities.fromJson(capabilitiesJson('finalized', manage: false)),
      ),
      isEmpty,
    );
    // An older server does not send the fields: no reopen, no cover.
    final old = {...capabilitiesJson('finalized')}
      ..remove('can_reopen')
      ..remove('can_edit_cover')
      ..remove('can_remove_cover');
    expect(eventActions(EventCapabilities.fromJson(old)), isEmpty);
  });
}
