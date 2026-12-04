import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/event_models.dart';
import 'package:dongino/api/events_api.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';

(EventsApi, FakeAdapter) _api(FakeHandler handler) {
  final adapter = FakeAdapter(handler);
  return (EventsApi(fakeDio(adapter)), adapter);
}

const _base = '/v1/groups/g1/events';

void main() {
  test('list sends repeated phases and reads Next-Cursor', () async {
    final (api, adapter) = _api(
      (r) => r.uri.queryParameters.containsKey('cursor')
          ? jsonBody(200, [eventSummaryJson(id: 'e2')])
          : jsonBody(
              200,
              [eventSummaryJson(end: '2026-12-03', time: '08:30')],
              headers: {
                'next-cursor': ['abc'],
              },
            ),
    );

    final first = await api.events(
      'g1',
      phases: [EventPhase.upcoming, EventPhase.active],
      limit: 20,
    );
    final second = await api.events('g1', cursor: first.nextCursor);

    final request = adapter.requests.first;
    expect((request.method, request.path), ('GET', _base));
    expect(request.uri.queryParametersAll['phase'], ['upcoming', 'active']);
    expect(request.uri.queryParameters['limit'], '20');
    expect(request.uri.queryParameters.containsKey('cursor'), isFalse);
    expect(adapter.requests.last.uri.queryParameters, {'cursor': 'abc'});

    final event = first.events.single;
    expect(event.startDate, DateTime.utc(2026, 12, 1));
    expect(event.endDate, DateTime.utc(2026, 12, 3));
    expect(event.startTime, '08:30');
    expect(event.phase, EventPhase.upcoming);
    expect(first.nextCursor, 'abc');
    expect(second.nextCursor, isNull);
    expect(second.events.single.id, 'e2');
  });

  test('create omits the attendees unless a list is given', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(201, eventJson(status: 'draft')),
    );
    const fields = <String, Object>{'name': 'کوه', 'start_date': '2026-12-01'};

    final created = await api.createEvent('g1', fields);
    await api.createEvent('g1', fields, attendees: []);
    await api.createEvent(
      'g1',
      fields,
      attendees: [const AttendeeInput('p1', weightPermille: 500)],
    );

    expect(created.status, EventStatus.draft);
    expect(created.capabilities.canPublish, isTrue);
    expect(adapter.requests.map((r) => (r.method, r.path)).toSet(), {
      ('POST', _base),
    });
    expect(adapter.requests[0].body, fields);
    expect(adapter.requests[1].body, {...fields, 'attendees': <Object>[]});
    expect(adapter.requests[2].body, {
      ...fields,
      'attendees': [
        {'person_id': 'p1', 'weight_permille': 500},
      ],
    });
  });

  test('get parses attendees, guests and the point', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(
        200,
        eventJson(
          latitude: 35,
          longitude: 51.4,
          guests: [guestJson(mode: 'sponsor', sponsor: 'p1')],
        ),
      ),
    );
    final event = await api.event('g1', 'e1');
    expect(adapter.requests.single.path, '$_base/e1');
    expect((event.latitude, event.longitude), (35.0, 51.4));
    expect(event.attendees, hasLength(3));
    expect(event.guests.single.mode, GuestMode.sponsor);
    expect(event.guests.single.sponsorPersonId, 'p1');
    expect(event.isFrozen, isFalse);
  });

  test('update sends only the changes, nulls included', () async {
    final (api, adapter) = _api((r) => jsonBody(200, eventJson()));
    await api.updateEvent('g1', 'e1', {'end_date': null, 'name': 'x'});
    final request = adapter.requests.single;
    expect((request.method, request.path), ('PATCH', '$_base/e1'));
    expect(request.body, {'end_date': null, 'name': 'x'});
  });

  test('delete, transfer and guest delete accept 204', () async {
    final (api, adapter) = _api((r) => jsonBody(204, null));
    await api.deleteEvent('g1', 'e1');
    await api.transferOrganizer('g1', 'e1', 'p2');
    await api.deleteGuest('g1', 'e1', 'x1');
    expect(adapter.requests.map((r) => (r.method, r.path)), [
      ('DELETE', '$_base/e1'),
      ('PUT', '$_base/e1/organizer'),
      ('DELETE', '$_base/e1/guests/x1'),
    ]);
    expect(adapter.requests[1].body, {'organizer_person_id': 'p2'});
  });

  test('publish, cancel and finalize post without a body', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(200, eventJson(status: 'finalized')),
    );
    await api.publish('g1', 'e1');
    await api.cancel('g1', 'e1');
    final done = await api.finalize('g1', 'e1');
    expect(adapter.requests.map((r) => (r.method, r.path, r.body)), [
      ('POST', '$_base/e1/publish', null),
      ('POST', '$_base/e1/cancel', null),
      ('POST', '$_base/e1/finalize', null),
    ]);
    expect(done.isFrozen, isTrue);
    expect(done.attendees.every((a) => a.frozen), isTrue);
  });

  test('attendees are replaced and changed one by one', () async {
    final (api, adapter) = _api(
      (r) => r.method == 'PUT'
          ? jsonBody(200, eventJson())
          : jsonBody(200, attendeeJson('p4', weight: 250, weightOverride: 250)),
    );
    await api.replaceAttendees('g1', 'e1', [
      const AttendeeInput('p1'),
      const AttendeeInput('p4', bearerPersonId: 'p2'),
    ]);
    final changed = await api.updateAttendee('g1', 'e1', 'p4', {
      'weight_permille': 250,
      'bearer_person_id': null,
    });
    expect(adapter.requests[0].path, '$_base/e1/attendees');
    expect(adapter.requests[0].body, {
      'attendees': [
        {'person_id': 'p1'},
        {'person_id': 'p4', 'bearer_person_id': 'p2'},
      ],
    });
    expect(
      (adapter.requests[1].method, adapter.requests[1].path),
      ('PATCH', '$_base/e1/attendees/p4'),
    );
    expect(adapter.requests[1].body, {
      'weight_permille': 250,
      'bearer_person_id': null,
    });
    expect(changed.weightOverridePermille, 250);
  });

  test('guests are added and changed', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(r.method == 'POST' ? 201 : 200, guestJson()),
    );
    await api.createGuest(
      'g1',
      'e1',
      displayName: 'مینا',
      weightPermille: 500,
      mode: GuestMode.shared,
    );
    await api.updateGuest('g1', 'e1', 'x1', {'mode': 'self'});
    expect(
      (adapter.requests[0].method, adapter.requests[0].path),
      ('POST', '$_base/e1/guests'),
    );
    expect(adapter.requests[0].body, {
      'display_name': 'مینا',
      'weight_permille': 500,
      'mode': 'shared',
    });
    expect(
      (adapter.requests[1].method, adapter.requests[1].path),
      ('PATCH', '$_base/e1/guests/x1'),
    );
  });

  final operations = <String, Future<void> Function(EventsApi)>{
    'list': (a) => a.events('g1'),
    'create': (a) => a.createEvent('g1', {'name': 'x'}),
    'get': (a) => a.event('g1', 'e1'),
    'update': (a) => a.updateEvent('g1', 'e1', {'name': 'x'}),
    'delete': (a) => a.deleteEvent('g1', 'e1'),
    'publish': (a) => a.publish('g1', 'e1'),
    'cancel': (a) => a.cancel('g1', 'e1'),
    'finalize': (a) => a.finalize('g1', 'e1'),
    'transfer': (a) => a.transferOrganizer('g1', 'e1', 'p2'),
    'replace attendees': (a) => a.replaceAttendees('g1', 'e1', []),
    'update attendee': (a) => a.updateAttendee('g1', 'e1', 'p1', {}),
    'create guest': (a) => a.createGuest(
      'g1',
      'e1',
      displayName: 'x',
      weightPermille: 1000,
      mode: GuestMode.self,
    ),
    'update guest': (a) => a.updateGuest('g1', 'e1', 'x1', {}),
    'delete guest': (a) => a.deleteGuest('g1', 'e1', 'x1'),
    'set cover': (a) => a.setCover('g1', 'e1', Uint8List.fromList([1])),
    'delete cover': (a) => a.deleteCover('g1', 'e1'),
  };

  test('all sixteen operations are covered', () {
    expect(operations, hasLength(16));
  });

  test('the cover is sent as one file and removed with DELETE', () async {
    final (api, adapter) = _api(
      (r) => jsonBody(
        200,
        eventJson(cover: r.method == 'PUT' ? 'https://s.example.org/c' : null),
      ),
    );

    final set = await api.setCover('g1', 'e1', Uint8List.fromList([1, 2]));
    final removed = await api.deleteCover('g1', 'e1');

    expect(set.coverUrl, 'https://s.example.org/c');
    expect(removed.coverUrl, isNull);
    expect([for (final r in adapter.requests) '${r.method} ${r.path}'], [
      'PUT $_base/e1/cover',
      'DELETE $_base/e1/cover',
    ]);
    final form = adapter.requests.first.body! as FormData;
    expect(form.files.single.key, 'file');
    expect(form.files.single.value.filename, 'cover');
    expect(form.files.single.value.length, 2);
  });

  test('reads the card fields, and does without them', () async {
    final full = eventJson()
      ..addAll({
        'cover_url': 'https://s.example.org/c',
        'expense_total': 900000,
        'weight_total_permille': 2500,
        'attendee_preview': [previewJson('p1', name: null)],
        'my_net': -150000,
      });
    final old = eventJson()
      ..removeWhere(
        (key, _) => const {
          'cover_url',
          'expense_total',
          'weight_total_permille',
          'attendee_preview',
          'my_net',
        }.contains(key),
      );
    (old['capabilities']! as Map)
      ..remove('can_edit_cover')
      ..remove('can_remove_cover');

    final (newApi, _) = _api((r) => jsonBody(200, full));
    final event = await newApi.event('g1', 'e1');
    expect(event.coverUrl, 'https://s.example.org/c');
    expect(event.expenseTotal, 900000);
    expect(event.weightTotalPermille, 2500);
    expect(event.attendeePreview.single.personId, 'p1');
    expect(event.attendeePreview.single.displayName, isNull);
    expect(event.myNet, -150000);
    expect(event.capabilities.canEditCover, isTrue);

    final (oldApi, _) = _api((r) => jsonBody(200, old));
    final plain = await oldApi.event('g1', 'e1');
    expect(plain.coverUrl, isNull);
    expect(plain.expenseTotal, 0);
    expect(plain.weightTotalPermille, 0);
    expect(plain.attendeePreview, isEmpty);
    expect(plain.myNet, isNull);
    expect(plain.capabilities.canEditCover, isFalse);
    expect(plain.capabilities.canRemoveCover, isFalse);
  });

  for (final MapEntry(:key, :value) in operations.entries) {
    test('$key throws the classified error', () async {
      final (api, _) = _api((r) => errorBody(404, 'not_found'));
      await expectLater(
        value(api),
        throwsA(
          isA<ApiException>()
              .having((e) => e.code, 'code', ApiErrorCode.notFound)
              .having((e) => e.statusCode, 'status', 404),
        ),
      );
    });
  }

  for (final (status, code) in [
    (400, 'invalid_event_name'),
    (400, 'invalid_dates'),
    (400, 'invalid_location'),
    (400, 'invalid_cursor'),
    (400, 'invalid_person'),
    (400, 'invalid_display_name'),
    (400, 'invalid_bearer'),
    (400, 'invalid_sponsor'),
    (400, 'invalid_organizer'),
    (403, 'not_admin'),
    (409, 'invalid_transition'),
    (409, 'not_editable'),
    (409, 'event_not_started'),
    (409, 'no_attendees'),
    (409, 'would_lose_access'),
    (409, 'limit_reached'),
    (429, 'rate_limited'),
    (503, 'unavailable'),
  ]) {
    test('maps $code', () async {
      final (api, _) = _api((r) => errorBody(status, code));
      await expectLater(
        api.finalize('g1', 'e1'),
        throwsA(
          isA<ApiException>().having((e) => e.code.wire, 'code', code),
        ),
      );
    });
  }

  test('a body of the wrong shape is an unknown error', () async {
    final (api, _) = _api((r) => jsonBody(200, {'id': 1}));
    await expectLater(
      api.event('g1', 'e1'),
      throwsA(
        isA<ApiException>().having(
          (e) => e.code,
          'code',
          ApiErrorCode.unknown,
        ),
      ),
    );
  });
}
