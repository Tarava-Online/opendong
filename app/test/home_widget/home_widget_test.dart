import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/expenses/receipt_services.dart';
import 'package:dongino/features/expenses/quick_expense_screen.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:dongino/home_widget/home_widget_platform.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/expenses.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

class _FakeWidget implements HomeWidgetPlatform {
  _FakeWidget({this.pending, this.pinnable = false});

  String? pending;
  bool pinnable;
  bool pinResult = true;
  int pins = 0;
  void Function()? _onTap;

  @override
  void listen(void Function() onTap) => _onTap = onTap;

  @override
  Future<String?> takeTap() async {
    final tap = pending;
    pending = null;
    return tap;
  }

  @override
  Future<bool> canPin() async => pinnable;

  @override
  Future<bool> pin() async {
    pins++;
    return pinResult;
  }

  Future<void> tap(WidgetTester tester, String category) async {
    pending = category;
    _onTap!();
    await tester.pumpAndSettle();
  }
}

final _people = [
  attendeeJson('p1', name: 'علی'),
  attendeeJson('p2', name: 'رضا'),
  attendeeJson('p4', name: 'نیکا', kind: 'dependent', bearer: 'p1'),
];

/// The app with [events] of group g1 on a fake server.
class _Server {
  _Server({
    List<Map<String, Object?>>? events,
    this.handler,
    String? lastEvent,
    MemoryKeyValueStore? kv,
  }) : events = events ?? [eventJson(attendees: _people)],
       kv =
           kv ??
           MemoryKeyValueStore({
             SessionStore.refreshTokenKey: 'odr1_stored',
             if (lastEvent != null)
               SessionStore.lastExpensePlaceKey: jsonEncode({
                 'group_id': 'g1',
                 'event_id': lastEvent,
               }),
           });

  final List<Map<String, Object?>> events;
  final FakeResponse? handler;
  final MemoryKeyValueStore kv;

  late final fakes = GroupsFakes((r) {
    final answer = handler?.call(r);
    if (answer != null) return answer;
    if (r.method == 'POST' && r.path.endsWith('/expenses')) {
      return jsonBody(201, expenseJson(id: formId));
    }
    if (r.method != 'GET') return null;
    if (r.path == '/v1/groups/g1/events') return jsonBody(200, events);
    for (final event in events) {
      final path = '/v1/groups/g1/events/${event['id']}';
      if (r.path == path) return jsonBody(200, event);
      if (r.path == '$path/expenses') {
        return jsonBody(200, expenseListJson([]));
      }
    }
    return null;
  }, kv: kv);

  List<RecordedRequest> get writes => fakes.writes;

  Future<void> start(WidgetTester tester, _FakeWidget widget) => pumpApp(
    tester,
    overrides: [
      ...fakes.overrides,
      homeWidgetPlatformProvider.overrideWithValue(widget),
      newExpenseIdProvider.overrideWithValue(() => formId),
      secureWindowProvider.overrideWithValue(RecordingSecureWindow()),
    ],
  );
}

Map<String, Object?> _body(RecordedRequest r) =>
    Map<String, Object?>.from(r.body! as Map);

final _form = find.byType(QuickExpenseScreen);

Future<void> _save(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('quick-save')));
  await tester.pumpAndSettle();
}

String _message(WidgetTester tester) =>
    tester.widget<Text>(find.byKey(const Key('quick-message'))).data!;

void main() {
  setUpAll(loadAppFonts);

  testWidgets('the tap that started the app: only the amount is typed', (
    tester,
  ) async {
    final server = _Server();
    await server.start(tester, _FakeWidget(pending: 'food'));

    expect(_form, findsOneWidget);
    // Where it goes is on screen.
    expect(
      find.descendant(of: _form, matching: find.text('کوه توچال')),
      findsOneWidget,
    );
    await tester.enterText(find.byKey(const Key('quick-amount')), '۴۰۰۰۰۰');
    await _save(tester);

    expect(server.writes.single.path, expensesPath);
    expect(_body(server.writes.single), {
      'id': formId,
      'title': 'غذا',
      'category': 'food',
      'kind': 'lump',
      'amount': 400000,
      'payers': [
        {'person_id': 'p1', 'amount': 400000},
      ],
    });
    expect(_form, findsNothing);
    expect(find.text('هزینه در «کوه توچال» ثبت شد'), findsOneWidget);
    expect(jsonDecode(server.kv.data[SessionStore.lastExpensePlaceKey]!), {
      'group_id': 'g1',
      'event_id': 'e1',
    });
  });

  testWidgets('nothing opens without a tap', (tester) async {
    await _Server().start(tester, _FakeWidget());
    expect(_form, findsNothing);
  });

  testWidgets('a second tap changes the category and keeps the amount', (
    tester,
  ) async {
    final server = _Server();
    final widget = _FakeWidget();
    await server.start(tester, widget);
    await widget.tap(tester, 'food');
    await tester.enterText(find.byKey(const Key('quick-amount')), '5000');
    await widget.tap(tester, 'fuel');

    expect(_form, findsOneWidget);
    await _save(tester);
    expect(_body(server.writes.single)['category'], 'fuel');
    expect(_body(server.writes.single)['title'], 'سوخت');
    expect(_body(server.writes.single)['amount'], 5000);
    // Closed: the next tap opens a new form.
    await widget.tap(tester, '');
    expect(_form, findsOneWidget);
  });

  testWidgets('a typed title is kept and «+» has no category', (tester) async {
    final server = _Server();
    await server.start(tester, _FakeWidget(pending: ''));
    await tester.enterText(find.byKey(const Key('quick-amount')), '5000');
    await tester.enterText(find.byKey(const Key('quick-title')), 'زغال');
    await _save(tester);
    expect(_body(server.writes.single)['category'], 'other');
    expect(_body(server.writes.single)['title'], 'زغال');
  });

  testWidgets('an unclear event is asked for, never guessed', (tester) async {
    final server = _Server(
      events: [
        eventJson(attendees: _people),
        eventJson(id: 'e2', name: 'سفر شمال', attendees: _people),
      ],
    );
    await server.start(tester, _FakeWidget(pending: 'food'));
    await tester.enterText(find.byKey(const Key('quick-amount')), '5000');
    await _save(tester);
    expect(_message(tester), 'دورهمی را انتخاب کن');
    expect(server.writes, isEmpty);

    await tester.tap(find.byKey(const Key('quick-event')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('quick-event-e2')));
    await tester.pumpAndSettle();
    await _save(tester);
    expect(server.writes.single.path, '/v1/groups/g1/events/e2/expenses');
  });

  testWidgets('the event used last is offered first', (tester) async {
    final server = _Server(
      lastEvent: 'e2',
      events: [
        eventJson(attendees: _people),
        eventJson(id: 'e2', name: 'سفر شمال', attendees: _people),
      ],
    );
    await server.start(tester, _FakeWidget(pending: 'food'));
    await tester.enterText(find.byKey(const Key('quick-amount')), '5000');
    await _save(tester);
    expect(server.writes.single.path, '/v1/groups/g1/events/e2/expenses');
  });

  testWidgets('a user who does not attend must name the payer', (tester) async {
    final server = _Server(
      events: [
        eventJson(attendees: [attendeeJson('p2', name: 'رضا')]),
      ],
    );
    await server.start(tester, _FakeWidget(pending: 'food'));
    await tester.enterText(find.byKey(const Key('quick-amount')), '5000');
    await _save(tester);
    expect(server.writes, isEmpty);
    expect(find.byKey(const Key('quick-message')), findsOneWidget);

    await tapVisible(tester, find.byKey(const Key('quick-payer-p2')));
    await _save(tester);
    expect(_body(server.writes.single)['payers'], [
      {'person_id': 'p2', 'amount': 5000},
    ]);
  });

  testWidgets('an empty amount is not sent', (tester) async {
    final server = _Server();
    await server.start(tester, _FakeWidget(pending: 'food'));
    await _save(tester);
    expect(find.byKey(const Key('quick-message')), findsOneWidget);
    expect(server.writes, isEmpty);
  });

  testWidgets('a lost answer: same id again, and the event is locked', (
    tester,
  ) async {
    var lost = true;
    final server = _Server(
      lastEvent: 'e1',
      events: [
        eventJson(attendees: _people),
        eventJson(id: 'e2', name: 'سفر شمال', attendees: _people),
      ],
      handler: (r) => lost && r.method == 'POST'
          ? throw DioException(
              requestOptions: RequestOptions(path: r.path),
              type: DioExceptionType.connectionError,
            )
          : null,
    );
    await server.start(tester, _FakeWidget(pending: 'food'));
    await tester.enterText(find.byKey(const Key('quick-amount')), '5000');
    await _save(tester);
    expect(find.byKey(const Key('quick-message')), findsOneWidget);
    await tester.tap(find.byKey(const Key('quick-event')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('quick-event-e2')), findsNothing);

    lost = false;
    await _save(tester);
    expect([for (final w in server.writes) _body(w)['id']], [formId, formId]);
    expect(_form, findsNothing);
  });

  testWidgets('no open event is explained', (tester) async {
    await _Server(events: []).start(tester, _FakeWidget(pending: 'food'));
    expect(find.byKey(const Key('quick-no-event')), findsOneWidget);
    expect(find.byKey(const Key('quick-save')), findsNothing);
  });

  testWidgets('signed out, the tap is dropped', (tester) async {
    final server = _Server(kv: MemoryKeyValueStore());
    final widget = _FakeWidget(pending: 'food');
    await server.start(tester, widget);
    expect(authStateOf(tester).status, AuthStatus.signedOut);
    expect(_form, findsNothing);
    expect(widget.pending, isNull);
  });

  testWidgets('the event screen under the form shows the new expense', (
    tester,
  ) async {
    final widget = _FakeWidget();
    final server = _Server();
    await server.start(tester, widget);
    await tapVisible(tester, find.byKey(const Key('event-e1')));
    int lists() => server.fakes.adapter.requests
        .where((r) => r.method == 'GET' && r.path == expensesPath)
        .length;
    final before = lists();
    await widget.tap(tester, 'food');
    await tester.enterText(find.byKey(const Key('quick-amount')), '5000');
    await _save(tester);
    expect(lists(), before + 1);
  });

  testWidgets('the profile offers the widget only where it can be added', (
    tester,
  ) async {
    final widget = _FakeWidget(pinnable: true)..pinResult = false;
    await _Server().start(tester, widget);
    await tester.tap(find.text('پروفایل'));
    await tester.pumpAndSettle();
    await tapVisible(tester, find.byKey(const Key('add-home-widget')));
    expect(widget.pins, 1);
    // The launcher refused: the other way is explained.
    expect(find.textContaining('ویجت اضافه نشد'), findsOneWidget);
  });

  testWidgets('no button where the launcher cannot add it', (tester) async {
    await _Server().start(tester, _FakeWidget());
    await tester.tap(find.text('پروفایل'));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('add-home-widget')), findsNothing);
  });

  group('the place of the last expense', () {
    const place = (groupId: 'g1', eventId: 'e1');

    test('ends with the session', () async {
      final kv = MemoryKeyValueStore();
      final store = SessionStore(kv);
      await store.saveLastExpensePlace(place, generation: store.generation);
      expect(await store.readLastExpensePlace(), place);
      final before = store.generation;
      await store.clearSession();
      expect(kv.data, isEmpty);
      // An answer that arrives after the logout leaves nothing behind.
      await store.saveLastExpensePlace(place, generation: before);
      expect(kv.data, isEmpty);
    });

    test('unreadable storage counts as none', () async {
      final store = SessionStore(
        MemoryKeyValueStore({SessionStore.lastExpensePlaceKey: '{nonsense'}),
      );
      expect(await store.readLastExpensePlace(), isNull);
    });
  });
}
