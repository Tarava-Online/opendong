import 'package:dongino/events/event_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

Map<String, Object?> _request({
  String kind = 'bearer',
  String person = 'p2',
  String by = 'p2',
  List<String> dependents = const ['p6', 'p99'],
}) => {
  'id': 'r1',
  'kind': kind,
  'person_id': person,
  'to_person_id': 'p1',
  'requested_by_person_id': by,
  'dependent_ids': dependents,
  'created_at': '2026-12-16T08:00:00Z',
  'expires_at': '2026-12-30T08:00:00Z',
};

/// Reza (p2) has the child Arash (p6).
List<Map<String, Object?>> _people() => [
  ...twoHouseholds(),
  personJson('p6', name: 'آرش', kind: 'dependent', bearer: 'p2', guardian: 'p2'),
];

Future<GroupsFakes> _open(
  WidgetTester tester, {
  FakeResponse? handler,
  List<Map<String, Object?>> incoming = const [],
  List<Map<String, Object?>>? people,
}) async {
  final fakes = GroupsFakes(
    (r) => handler?.call(r),
    people: people ?? _people(),
  )..incoming = [...incoming];
  await openApp(tester, fakes);
  await openGroupScreen(tester);
  return fakes;
}

List<String>? _listedEvents(WidgetTester tester) => containerOf(
  tester,
).read(eventListProvider).events?.map((e) => e.id).toList();

void main() {
  setUpAll(loadAppFonts);

  // Who pays decides which open events the caller sees (ADR-0017).
  group('the events list is loaded again', () {
    for (final (title, method, before, after) in [
      ('after an accept', 'POST', <String>[], ['e1']),
      ('after stopping', 'PATCH', ['e1'], <String>[]),
    ]) {
      testWidgets(title, (tester) async {
        var visible = before;
        final fakes = GroupsFakes((r) {
          if (r.method == 'GET' && r.path == '/v1/groups/g1/events') {
            return jsonBody(200, [for (final id in visible) eventJson(id: id)]);
          }
          if (r.method != method) return null;
          visible = after;
          return method == 'POST'
              ? jsonBody(204, null)
              : jsonBody(200, personJson('p3', name: 'سارا'));
        }, people: _people())..incoming = [_request()];
        await openApp(tester, fakes);
        expect(_listedEvents(tester), before);

        await openGroupScreen(tester);
        if (method == 'POST') {
          await tapVisible(tester, find.byKey(const Key('accept-r1')));
        } else {
          await tapVisible(tester, find.byKey(const Key('stop-paying-p3')));
          await tapVisible(
            tester,
            find.widgetWithText(FilledButton, 'دیگر نمی‌پردازم'),
          );
        }
        expect(fakes.writes.single.method, method);
        await tester.tap(find.byType(BackButton));
        await tester.pumpAndSettle();
        expect(_listedEvents(tester), after);
      });
    }
  });

  group('incoming requests', () {
    testWidgets('a request to pay names the asker and who comes along', (
      tester,
    ) async {
      await _open(tester, incoming: [_request()]);
      expect(find.text('درخواست‌های منتظر پاسخ تو: ۱'), findsOneWidget);
      expect(find.text('رضا از تو خواسته سهمش را بپردازی'), findsOneWidget);
      // The unknown id is skipped.
      expect(find.text('همراهش: آرش'), findsOneWidget);
      expect(find.textContaining('p99'), findsNothing);
      expect(
        find.textContaining('هر وقت بخواهی می‌توانی تمامش کنی'),
        findsOneWidget,
      );
    });

    testWidgets('a hand-over names the dependent', (tester) async {
      await _open(
        tester,
        incoming: [
          _request(kind: 'guardian', person: 'p6', dependents: ['p6']),
        ],
      );
      expect(
        find.text('رضا از تو خواسته سرپرستی آرش را بگیری'),
        findsOneWidget,
      );
      expect(find.textContaining('کسی که سهم تو را می‌پردازد'), findsOneWidget);
      expect(find.textContaining('همراهش'), findsNothing);
    });

    testWidgets('unknown people are never shown by id', (tester) async {
      await _open(
        tester,
        incoming: [
          _request(kind: 'guardian', person: 'p98', by: 'p97', dependents: []),
        ],
      );
      expect(
        find.text(
          'یکی از اعضا از تو خواسته سرپرستی یک فرد بدون حساب را بگیری',
        ),
        findsOneWidget,
      );
      expect(find.textContaining('p9'), findsNothing);
    });

    testWidgets('no requests, no card', (tester) async {
      await _open(tester);
      expect(find.textContaining('درخواست‌های منتظر'), findsNothing);
      expect(find.byKey(const Key('accept-r1')), findsNothing);
    });

    testWidgets('a failed list load leaves the group usable', (tester) async {
      await _open(
        tester,
        handler: (r) => r.path.endsWith('/bearer-requests')
            ? errorBody(404, 'not_found')
            : null,
      );
      expect(find.byKey(const Key('household-p1')), findsOneWidget);
      expect(find.byKey(const Key('accept-r1')), findsNothing);
    });

    for (final action in ['accept', 'decline']) {
      testWidgets('$action answers and reloads', (tester) async {
        late final GroupsFakes fakes;
        fakes = GroupsFakes((r) {
          if (r.method != 'POST') return null;
          fakes.incoming = [];
          return jsonBody(204, null);
        }, people: _people())..incoming = [_request()];
        await openApp(tester, fakes);
        await openGroupScreen(tester);
        final before = fakes.adapter.count('/v1/groups/g1/people');

        await tapVisible(tester, find.byKey(Key('$action-r1')));

        expect(fakes.writes.single.method, 'POST');
        expect(
          fakes.writes.single.path,
          '/v1/groups/g1/bearer-requests/r1/$action',
        );
        expect(fakes.adapter.count('/v1/groups/g1/people'), before + 1);
        expect(find.byKey(Key('$action-r1')), findsNothing);
      });
    }

    for (final (code, message, stays) in [
      ('request_closed', 'این درخواست دیگر باز نیست.', false),
      ('bearer_chain', 'پرداخت‌کننده باید عضوی باشد', true),
    ]) {
      testWidgets('accept shows $code and reloads', (tester) async {
        late final GroupsFakes fakes;
        fakes = GroupsFakes((r) {
          if (r.method != 'POST') return null;
          // A closed request is gone from the list; a chain stays pending.
          if (!stays) fakes.incoming = [];
          return errorBody(409, code);
        }, people: _people())..incoming = [_request()];
        await openApp(tester, fakes);
        await openGroupScreen(tester);
        final before = fakes.adapter.count('/v1/groups/g1/bearer-requests');

        await tapVisible(tester, find.byKey(const Key('accept-r1')));

        expect(find.textContaining(message), findsOneWidget);
        expect(
          fakes.adapter.count('/v1/groups/g1/bearer-requests'),
          before + 1,
        );
        expect(
          find.byKey(const Key('accept-r1')),
          stays ? findsOneWidget : findsNothing,
        );
      });
    }
  });

  group('paying for others', () {
    testWidgets('lists the members the caller pays for', (tester) async {
      await _open(
        tester,
        people: [
          ..._people(),
          personJson(
            'p7',
            name: 'مانی',
            kind: 'dependent',
            bearer: 'p1',
            guardian: 'p3',
          ),
        ],
      );
      final card = find.byKey(const Key('paying-for'));
      expect(
        find.descendant(of: card, matching: find.text('سارا')),
        findsOneWidget,
      );
      expect(
        find.descendant(of: card, matching: find.text('مانی')),
        findsOneWidget,
      );
      // Nika is the caller's own dependent and Reza pays for himself.
      for (final name in ['نیکا', 'رضا', 'آرش']) {
        expect(
          find.descendant(of: card, matching: find.text(name)),
          findsNothing,
          reason: name,
        );
      }
      expect(find.byKey(const Key('stop-paying-p3')), findsOneWidget);
    });

    testWidgets('nobody to pay for, no card', (tester) async {
      await _open(tester, people: [personJson('p1', role: 'admin')]);
      expect(find.byKey(const Key('paying-for')), findsNothing);
    });

    testWidgets('stopping asks first', (tester) async {
      final fakes = await _open(tester);
      await tapVisible(tester, find.byKey(const Key('stop-paying-p3')));
      expect(find.text('دیگر سهم سارا را نپردازی؟'), findsOneWidget);
      expect(find.textContaining('همین حالا اثر می‌کند'), findsOneWidget);
      await tapVisible(tester, find.text('انصراف'));
      expect(fakes.writes, isEmpty);
    });

    testWidgets('stopping hands the share back to the member', (tester) async {
      late final GroupsFakes fakes;
      fakes = GroupsFakes((r) {
        if (r.method != 'PATCH') return null;
        final sara = personJson('p3', name: 'سارا');
        fakes.people = [
          for (final p in _people())
            if (p['id'] == 'p3') sara else p,
        ];
        return jsonBody(200, sara);
      }, people: _people());
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.byKey(const Key('stop-paying-p3')));
      await tapVisible(
        tester,
        find.widgetWithText(FilledButton, 'دیگر نمی‌پردازم'),
      );

      expect(fakes.writes.single.method, 'PATCH');
      expect(fakes.writes.single.path, '/v1/groups/g1/people/p3');
      expect(fakes.writes.single.body, {'bearer_person_id': 'p3'});
      expect(find.byKey(const Key('paying-for')), findsNothing);
      expect(find.byKey(const Key('household-p3')), findsOneWidget);
    });
  });
}
