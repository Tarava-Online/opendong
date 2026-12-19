import 'package:dongino/events/event_logic.dart';
import 'package:dongino/features/events/event_services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/ledger.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _base = '/v1/groups/g1/events';
const _menu = 'گزینه‌های دورهمی';

/// One event held by the fake server; [handler] answers first.
class _Server {
  _Server({Map<String, Object?>? event, this.handler})
    : event = event ?? eventJson();

  Map<String, Object?>? event;
  final FakeResponse? handler;
  final opened = <Uri>[];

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
    if (r.method == 'GET' && r.path.endsWith('/dong')) {
      return jsonBody(200, eventDongJson());
    }
    if (r.method == 'GET' && r.path == _base) {
      return jsonBody(200, [?shown]);
    }
    if (r.method == 'GET' && r.path.startsWith('$_base/')) {
      return shown == null
          ? errorBody(404, 'not_found')
          : jsonBody(200, shown);
    }
    return null;
  });

  Future<void> open(WidgetTester tester) => pumpApp(
    tester,
    overrides: [
      ...fakes.overrides,
      todayProvider.overrideWithValue(() => DateTime.utc(2026, 11, 25)),
      openMapsProvider.overrideWithValue((uri) async {
        opened.add(uri);
        return true;
      }),
      pickMapPointProvider.overrideWithValue(
        (context, initial) async => MapPoint(35.7, 51.4),
      ),
    ],
  );

  /// Opens the app and then the event's card.
  Future<void> openEvent(WidgetTester tester) async {
    await open(tester);
    await tapVisible(tester, find.byKey(const Key('event-e1')));
  }

  List<RecordedRequest> get writes => fakes.writes;
}

Future<void> _choose(WidgetTester tester, String action) async {
  await tester.tap(find.byTooltip(_menu));
  await tester.pumpAndSettle();
  await tester.tap(find.text(action));
  await tester.pumpAndSettle();
}

Future<void> _confirm(WidgetTester tester, String label) async {
  // The dialog's button, also when the page has one with the same label.
  await tester.tap(
    find.descendant(
      of: find.byType(AlertDialog),
      matching: find.widgetWithText(FilledButton, label),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _pickDay(WidgetTester tester, String row, String day) async {
  await tapVisible(tester, find.byKey(Key(row)));
  await tapVisible(tester, find.byKey(Key('day-$day')));
  await tapVisible(tester, find.text('تأیید'));
}

void main() {
  setUpAll(loadAppFonts);

  group('list', () {
    testWidgets('a page that adds nothing ends the list', (tester) async {
      final server = _Server(
        handler: (r) {
          if (r.method != 'GET' || r.path != _base) return null;
          final cursor = r.uri.queryParameters['cursor'];
          return jsonBody(
            200,
            cursor == null
                ? [for (var i = 0; i < 20; i++) eventSummaryJson(id: 'n$i')]
                : <Object>[],
            headers: {
              'next-cursor': ['c${(cursor ?? 'c1').length}x$cursor'],
            },
          );
        },
      );
      await server.open(tester);

      await tester.scrollUntilVisible(
        find.byKey(const Key('event-n19')),
        400,
        scrollable: find.descendant(
          of: find.byType(ListView),
          matching: find.byType(Scrollable),
        ),
        maxScrolls: 100,
      );
      for (var i = 0; i < 5; i++) {
        await tester.drag(find.byType(ListView), const Offset(0, -400));
        await tester.pumpAndSettle();
      }
      final queries = [
        for (final r in server.fakes.adapter.requests)
          if (r.path == _base) r.uri,
      ];
      expect(queries, hasLength(2));
    });

    testWidgets('filters by phase and loads further pages', (tester) async {
      final server = _Server(
        handler: (r) {
          if (r.method != 'GET' || r.path != _base) return null;
          final phases = r.uri.queryParametersAll['phase']!;
          if (phases.contains('past')) {
            return jsonBody(200, [
              eventSummaryJson(id: 'old', name: 'سفر قدیمی', phase: 'past'),
            ]);
          }
          if (!phases.contains('upcoming')) return jsonBody(200, <Object>[]);
          if (r.uri.queryParameters['cursor'] == 'c2') {
            return jsonBody(200, [eventSummaryJson(id: 'last')]);
          }
          return jsonBody(
            200,
            [for (var i = 0; i < 20; i++) eventSummaryJson(id: 'n$i')],
            headers: {
              'next-cursor': ['c2'],
            },
          );
        },
      );
      await server.open(tester);

      List<Uri> queries() => [
        for (final r in server.fakes.adapter.requests)
          if (r.path == _base) r.uri,
      ];
      expect(queries().single.queryParametersAll['phase'], [
        'upcoming',
        'active',
      ]);
      expect(find.byKey(const Key('event-n0')), findsOneWidget);
      expect(find.text('۱۰ آذر ۱۴۰۵'), findsWidgets);
      expect(find.text('۳ نفر'), findsWidgets);

      await tester.scrollUntilVisible(
        find.byKey(const Key('event-last')),
        400,
        scrollable: find.descendant(
          of: find.byType(ListView),
          matching: find.byType(Scrollable),
        ),
        maxScrolls: 100,
      );
      await tester.pumpAndSettle();
      expect(queries().last.queryParameters['cursor'], 'c2');
      expect(queries(), hasLength(2));

      // The filters scroll with the list: back to the top.
      await tester.scrollUntilVisible(
        find.text('گذشته'),
        -400,
        scrollable: find.descendant(
          of: find.byType(ListView),
          matching: find.byType(Scrollable),
        ),
      );
      await tester.tap(find.text('گذشته'));
      await tester.pumpAndSettle();
      expect(find.text('سفر قدیمی'), findsOneWidget);
      expect(find.byKey(const Key('event-last')), findsNothing);

      await tester.tap(find.text('پیش‌نویس'));
      await tester.pumpAndSettle();
      expect(find.text('پیش‌نویسی نداری'), findsOneWidget);
      expect(queries().last.queryParametersAll['phase'], ['draft']);
    });

    testWidgets('a failed load offers a retry', (tester) async {
      var fail = true;
      final server = _Server(
        handler: (r) => fail && r.path == _base
            ? errorBody(503, 'unavailable')
            : null,
      );
      await server.open(tester);
      expect(find.text('دورهمی‌ها دریافت نشدند'), findsOneWidget);
      fail = false;
      await tapVisible(tester, find.text('تلاش دوباره'));
      expect(find.byKey(const Key('event-e1')), findsOneWidget);
    });
  });

  group('create', () {
    Future<void> openForm(WidgetTester tester, _Server server) async {
      await server.open(tester);
      await tester.tap(find.text('دورهمی جدید'));
      await tester.pumpAndSettle();
    }

    _Server creating() {
      late final _Server server;
      return server = _Server(
        handler: (r) {
          if (r.method != 'POST' || r.path != _base) return null;
          server.event = eventJson(status: 'draft', name: 'لواسان');
          return jsonBody(201, server.event);
        },
      )..event = null;
    }

    testWidgets('sends dates and location, everyone attending', (
      tester,
    ) async {
      final server = creating();
      await openForm(tester, server);

      await tapVisible(tester, find.text('ساخت پیش‌نویس'));
      expect(find.text('تاریخ شروع را انتخاب کن'), findsOneWidget);
      expect(server.writes, isEmpty);

      await tester.enterText(fieldLabelled('نام دورهمی'), ' لواسان ');
      await _pickDay(tester, 'start-date', '1405-9-10');
      await _pickDay(tester, 'end-date', '1405-9-12');
      await tester.enterText(fieldLabelled('نام مکان (اختیاری)'), 'ویلا');
      await tapVisible(tester, find.byKey(const Key('map-point')));
      await tapVisible(tester, find.text('ساخت پیش‌نویس'));

      expect(server.writes.single.body, {
        'name': 'لواسان',
        'start_date': '2026-12-01',
        'end_date': '2026-12-03',
        'location_label': 'ویلا',
        'latitude': 35.7,
        'longitude': 51.4,
      });
      // The new draft's page.
      expect(
        find.textContaining('فقط برگزارکننده آن را می‌بیند'),
        findsOneWidget,
      );
    });

    testWidgets('sends a chosen attendee list', (tester) async {
      final server = creating();
      await openForm(tester, server);
      await tester.enterText(fieldLabelled('نام دورهمی'), 'لواسان');
      await _pickDay(tester, 'start-date', '1405-9-10');

      await tapVisible(tester, find.byKey(const Key('attendees')));
      expect(find.text('۴ نفر انتخاب شده'), findsOneWidget);
      await tapVisible(tester, find.byKey(const Key('pick-p2')));
      await tapVisible(tester, find.text('ذخیره'));
      await tapVisible(tester, find.text('ساخت پیش‌نویس'));

      expect((server.writes.single.body! as Map)['attendees'], [
        {'person_id': 'p1'},
        {'person_id': 'p3'},
        {'person_id': 'p4'},
      ]);
    });
  });

  group('hub', () {
    testWidgets('shows households, weights and opens maps', (tester) async {
      final server = _Server(
        event: eventJson(location: 'توچال', latitude: 35.8, longitude: 51.4),
      );
      await server.openEvent(tester);

      expect(find.text('برگزارکننده: علی'), findsOneWidget);
      expect(find.text('علی + ۲ نفر'), findsOneWidget);
      await tapVisible(tester, find.byKey(const Key('event-household-p1')));
      expect(find.text('خانوار علی'), findsOneWidget);
      expect(find.text('ضریب ۰٫۵ • پرداخت با علی'), findsOneWidget);
      await tester.tapAt(const Offset(10, 10));
      await tester.pumpAndSettle();
      // Chat and the gallery are tabs now: nothing is "coming soon".
      expect(find.text('به‌زودی'), findsNothing);
      expect(find.text('۰ تومان'), findsWidgets);

      // The map tab is the only way to the maps app.
      expect(find.byKey(const Key('open-maps')), findsNothing);
      await tapVisible(tester, find.byKey(const Key('tab-map')));
      expect(server.opened.single.scheme, 'geo');
    });

    testWidgets('the map tab sets a missing place for who may edit', (
      tester,
    ) async {
      final server = _Server(
        handler: (r) => r.method == 'PATCH' ? jsonBody(200, eventJson()) : null,
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.byKey(const Key('tab-map')));
      expect(server.writes.single.method, 'PATCH');
      expect(server.writes.single.path, '$_base/e1');
      expect(server.writes.single.body, {'latitude': 35.7, 'longitude': 51.4});
      expect(server.opened, isEmpty);
    });

    testWidgets('the map tab tells the others that no place is set', (
      tester,
    ) async {
      final server = _Server(event: eventJson(manage: false));
      await server.openEvent(tester);
      await tapVisible(tester, find.byKey(const Key('tab-map')));
      expect(
        find.text('برای این دورهمی مکانی ثبت نشده است'),
        findsOneWidget,
      );
      expect(server.writes, isEmpty);
      expect(server.opened, isEmpty);
    });

    testWidgets('overrides one attendance', (tester) async {
      final server = _Server(
        handler: (r) => r.method == 'PATCH'
            ? jsonBody(200, attendeeJson('p4'))
            : null,
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.byKey(const Key('event-household-p1')));
      await tapVisible(tester, find.byKey(const Key('attendee-p4')));

      await tapVisible(tester, find.text('ضریب ویژه این دورهمی'));
      await tapVisible(tester, find.textContaining('خردسال'));
      await tapVisible(tester, find.byKey(const Key('event-bearer-picker')));
      // Sara is paid for by Ali: not an eligible bearer.
      expect(
        find.widgetWithText(DropdownMenuItem<String>, 'سارا'),
        findsNothing,
      );
      // Reza is neither Nika's guardian or payer nor the caller.
      expect(
        find.widgetWithText(DropdownMenuItem<String>, 'رضا'),
        findsNothing,
      );
      // The menu's copy of the item; only its text takes the tap.
      await tester.tap(find.text('علی').last);
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('ذخیره'));

      expect(server.writes.single.path, '$_base/e1/attendees/p4');
      expect(server.writes.single.body, {
        'weight_permille': 250,
        'bearer_person_id': 'p1',
      });
    });

    testWidgets('an override from before the rule stays and saves', (
      tester,
    ) async {
      final server = _Server(
        event: eventJson(
          attendees: [
            attendeeJson('p1', name: 'علی'),
            attendeeJson(
              'p4',
              name: 'نیکا',
              kind: 'dependent',
              weight: 500,
              bearer: 'p2',
              bearerOverride: 'p2',
            ),
          ],
        ),
        handler: (r) => r.method == 'PATCH'
            ? jsonBody(200, attendeeJson('p4'))
            : null,
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.byKey(const Key('event-household-p2')));
      await tapVisible(tester, find.byKey(const Key('attendee-p4')));

      final picker = tester.widget<DropdownButton<String>>(
        find.descendant(
          of: find.byKey(const Key('event-bearer-picker')),
          matching: find.byType(DropdownButton<String>),
        ),
      );
      expect(picker.value, 'p2');
      expect(picker.items!.map((i) => i.value), ['', 'p1', 'p2']);

      await tapVisible(tester, find.text('ضریب ویژه این دورهمی'));
      await tapVisible(tester, find.textContaining('خردسال'));
      await tapVisible(tester, find.text('ذخیره'));
      expect(server.writes.single.body, {'weight_permille': 250});
    });

    testWidgets('a refused override in the attendee list says so', (
      tester,
    ) async {
      final server = _Server(
        handler: (r) =>
            r.method == 'PUT' ? errorBody(403, 'bearer_not_allowed') : null,
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.text('ویرایش حاضرین'));
      await tapVisible(tester, find.text('ذخیره'));
      expect(
        find.text('این شخص را نمی‌شود پرداخت‌کننده این نفر گذاشت.'),
        findsOneWidget,
      );
    });

    testWidgets('a refused override says so', (tester) async {
      final server = _Server(
        handler: (r) =>
            r.method == 'PATCH' ? errorBody(403, 'bearer_not_allowed') : null,
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.byKey(const Key('event-household-p1')));
      await tapVisible(tester, find.byKey(const Key('attendee-p4')));
      await tapVisible(tester, find.byKey(const Key('event-bearer-picker')));
      await tester.tap(find.text('علی').last);
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('ذخیره'));
      expect(
        find.text('این شخص را نمی‌شود پرداخت‌کننده این نفر گذاشت.'),
        findsOneWidget,
      );
    });

    testWidgets('replacing attendees keeps the overrides', (tester) async {
      final server = _Server(
        event: eventJson(
          attendees: [
            attendeeJson('p1', name: 'علی'),
            attendeeJson(
              'p4',
              name: 'نیکا',
              kind: 'dependent',
              weight: 250,
              bearer: 'p1',
              weightOverride: 250,
            ),
          ],
        ),
        handler: (r) =>
            r.method == 'PUT' ? errorBody(409, 'would_lose_access') : null,
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.text('ویرایش حاضرین'));
      await tapVisible(tester, find.byKey(const Key('pick-p2')));
      await tapVisible(tester, find.text('ذخیره'));

      expect(server.writes.single.body, {
        'attendees': [
          {'person_id': 'p1'},
          {'person_id': 'p2'},
          {'person_id': 'p4', 'weight_permille': 250},
        ],
      });
      expect(
        find.textContaining('دیگر دورهمی را نمی‌بینی'),
        findsOneWidget,
      );
    });

    testWidgets('a sponsored guest needs a sponsor', (tester) async {
      final server = _Server(
        handler: (r) =>
            r.method == 'POST' ? jsonBody(201, guestJson()) : null,
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.text('افزودن مهمان'));
      await tester.enterText(fieldLabelled('نام مهمان'), 'مینا');
      await tapVisible(tester, find.byKey(const Key('mode-sponsor')));
      await tapVisible(tester, find.text('ذخیره'));
      expect(find.text('میزبان را انتخاب کن'), findsOneWidget);
      expect(server.writes, isEmpty);

      await tapVisible(tester, find.byKey(const Key('sponsor-picker')));
      // Reza does not attend.
      expect(
        find.widgetWithText(DropdownMenuItem<String>, 'رضا'),
        findsNothing,
      );
      await tester.tap(find.text('علی').last);
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('ذخیره'));

      expect(server.writes.single.body, {
        'display_name': 'مینا',
        'weight_permille': 1000,
        'mode': 'sponsor',
        'sponsor_person_id': 'p1',
      });
    });

    testWidgets('publishes a draft', (tester) async {
      late final _Server server;
      server = _Server(
        event: eventJson(status: 'draft'),
        handler: (r) {
          if (r.path != '$_base/e1/publish') return null;
          server.event = eventJson();
          return jsonBody(200, server.event);
        },
      );
      await server.openEvent(tester);
      final button = find.byKey(const Key('publish-event'));
      expect(button, findsOneWidget);
      // Full width inside the header card, below the draft note.
      final note = find.textContaining('فقط برگزارکننده آن را می‌بیند');
      expect(
        tester.getTopLeft(button).dy,
        greaterThan(tester.getBottomLeft(note).dy),
      );
      expect(tester.getSize(button).width, greaterThan(280));
      // Not in the menu as well.
      await tester.tap(find.byTooltip(_menu));
      await tester.pumpAndSettle();
      expect(find.text('انتشار'), findsOneWidget);
      expect(find.byType(PopupMenuItem<EventAction>), findsWidgets);
      await tester.tapAt(const Offset(5, 700));
      await tester.pumpAndSettle();

      await tapVisible(tester, button);
      expect(find.text('دورهمی منتشر شود؟'), findsOneWidget);
      expect(server.writes, isEmpty);
      await tapVisible(tester, find.text('انصراف'));
      expect(server.writes, isEmpty);
      expect(find.byType(AlertDialog), findsNothing);

      await tapVisible(tester, button);
      await _confirm(tester, 'انتشار');

      expect(server.writes.single.path, '$_base/e1/publish');
      expect(find.text('پیش رو'), findsOneWidget);
      expect(button, findsNothing);
    });

    for (final (name, event) in [
      ('a scheduled event', eventJson()),
      ('a draft of someone else', eventJson(status: 'draft', manage: false)),
    ]) {
      testWidgets('no publish button on $name', (tester) async {
        await _Server(event: event).openEvent(tester);
        expect(find.byKey(const Key('publish-event')), findsNothing);
      });
    }

    testWidgets('publishing alone leaves no empty menu', (tester) async {
      await _Server(
        event: {
          ...eventJson(status: 'draft'),
          'capabilities': {
            ...capabilitiesJson('draft', manage: false),
            'can_publish': true,
          },
        },
      ).openEvent(tester);
      expect(find.byKey(const Key('publish-event')), findsOneWidget);
      expect(find.byTooltip(_menu), findsNothing);
    });

    testWidgets('cancels after a confirmation', (tester) async {
      late final _Server server;
      server = _Server(
        handler: (r) {
          if (r.path != '$_base/e1/cancel') return null;
          server.event = eventJson(status: 'cancelled');
          return jsonBody(200, server.event);
        },
      );
      await server.openEvent(tester);
      await _choose(tester, 'لغو دورهمی');
      await _confirm(tester, 'لغو دورهمی');

      expect(find.text('لغوشده'), findsOneWidget);
      expect(find.byTooltip(_menu), findsNothing);
    });

    testWidgets('finalize explains a refusal, then freezes', (tester) async {
      var early = true;
      late final _Server server;
      server = _Server(
        handler: (r) {
          if (r.path != '$_base/e1/finalize') return null;
          if (early) return errorBody(409, 'event_not_started');
          server.event = eventJson(status: 'finalized');
          return jsonBody(200, server.event);
        },
      );
      await server.openEvent(tester);
      await tapVisible(tester, find.byKey(const Key('finalize-event')));
      await _confirm(tester, 'نهایی کردن');
      expect(find.textContaining('هنوز شروع نشده'), findsOneWidget);
      expect(find.text('ثابت‌شده'), findsNothing);

      early = false;
      await tapVisible(tester, find.byKey(const Key('finalize-event')));
      await _confirm(tester, 'نهایی کردن');
      expect(find.text('ثابت‌شده'), findsOneWidget);
    });

    testWidgets('a finalized event is read-only', (tester) async {
      final server = _Server(
        event: eventJson(status: 'finalized', guests: [guestJson()]),
      );
      await server.openEvent(tester);

      expect(find.text('ثابت‌شده'), findsOneWidget);
      // All that is left is to reopen it or to change its cover.
      await tester.tap(find.byTooltip(_menu));
      await tester.pumpAndSettle();
      expect(find.byType(PopupMenuItem<EventAction>), findsNWidgets(2));
      expect(find.text('تصویر کاور'), findsOneWidget);
      expect(find.text('بازگشایی دورهمی'), findsOneWidget);
      await tester.tapAt(Offset.zero);
      await tester.pumpAndSettle();
      expect(find.text('ویرایش حاضرین'), findsNothing);
      expect(find.text('افزودن مهمان'), findsNothing);
      expect(find.byTooltip('گزینه‌های مهمان مینا'), findsNothing);
      await tapVisible(tester, find.byKey(const Key('event-household-p1')));
      await tapVisible(tester, find.byKey(const Key('attendee-p4')));
      expect(find.text('ضریب ویژه این دورهمی'), findsNothing);
    });

    testWidgets('losing sight after a transfer returns to the list', (
      tester,
    ) async {
      late final _Server server;
      server = _Server(
        handler: (r) {
          if (r.method != 'PUT') return null;
          server.event = null;
          return jsonBody(204, null);
        },
      );
      await server.openEvent(tester);
      await _choose(tester, 'واگذاری برگزارکننده');
      await tester.tap(find.byKey(const Key('organizer-p3')));
      await tester.pumpAndSettle();
      await _confirm(tester, 'واگذار کن');

      expect(server.writes.single.body, {'organizer_person_id': 'p3'});
      expect(find.byType(NavigationBar), findsOneWidget);
      expect(find.byKey(const Key('event-e1')), findsNothing);
      expect(find.textContaining('دورهمی پیدا نشد'), findsOneWidget);
    });

    testWidgets('deletes a draft and returns to the list', (tester) async {
      late final _Server server;
      server = _Server(
        event: eventJson(status: 'draft'),
        handler: (r) {
          if (r.method != 'DELETE') return null;
          server.event = null;
          return jsonBody(204, null);
        },
      );
      await server.openEvent(tester);
      await _choose(tester, 'حذف پیش‌نویس');
      await _confirm(tester, 'حذف پیش‌نویس');

      expect(server.writes.single.method, 'DELETE');
      expect(find.byType(NavigationBar), findsOneWidget);
      expect(find.byKey(const Key('event-e1')), findsNothing);
    });

    testWidgets('an edit sends only what changed', (tester) async {
      final server = _Server(
        handler: (r) =>
            r.method == 'PATCH' ? jsonBody(200, eventJson()) : null,
      );
      await server.openEvent(tester);
      await _choose(tester, 'ویرایش مشخصات');
      await tester.enterText(fieldLabelled('نام دورهمی'), 'دربند');
      await tapVisible(tester, find.text('ذخیره'));
      expect(server.writes.single.body, {'name': 'دربند'});
    });
  });
}
