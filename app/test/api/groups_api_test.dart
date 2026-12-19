import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/features/auth/auth_error_text.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/l10n/gen/app_localizations_fa.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/groups.dart';

late FakeAdapter adapter;

GroupsApi _api(FakeHandler handler) {
  adapter = FakeAdapter(handler);
  return GroupsApi(fakeDio(adapter));
}

void _expectRequest(String method, String path, [Object? body]) {
  final request = adapter.requests.single;
  expect(request.method, method);
  expect(request.path, path);
  expect(request.body, body);
}

void main() {
  group('every groups operation', () {
    test('groupsList', () async {
      final api = _api(
        (r) => jsonBody(200, [groupJson(), groupJson(id: 'g2', role: 'member')]),
      );
      final groups = await api.groups();
      _expectRequest('GET', '/v1/groups');
      expect(groups.map((g) => g.id), ['g1', 'g2']);
      expect(groups.first.isAdmin, isTrue);
      expect(groups.last.myRole, GroupRole.member);
      expect(groups.first.custodianPersonId, isNull);
      expect(groups.first.peopleCount, 3);
    });

    test('groupCreate', () async {
      final api = _api((r) => jsonBody(201, groupJson()));
      await api.createGroup(name: 'کوه', myWeightPermille: 750);
      _expectRequest('POST', '/v1/groups', {
        'name': 'کوه',
        'my_weight_permille': 750,
      });
    });

    test('groupCreate without a weight sends only the name', () async {
      final api = _api((r) => jsonBody(201, groupJson()));
      await api.createGroup(name: 'کوه');
      _expectRequest('POST', '/v1/groups', {'name': 'کوه'});
    });

    test('groupGet', () async {
      final api = _api((r) => jsonBody(200, groupJson(custodianId: 'p2')));
      final group = await api.group('g1');
      _expectRequest('GET', '/v1/groups/g1');
      expect(group.custodianPersonId, 'p2');
    });

    test('groupUpdate sends a null custodian', () async {
      final api = _api((r) => jsonBody(200, groupJson()));
      await api.updateGroup('g1', {'custodian_person_id': null});
      _expectRequest('PATCH', '/v1/groups/g1', {'custodian_person_id': null});
    });

    test('groupLeave', () async {
      final api = _api((r) => jsonBody(204, null));
      await api.leaveGroup('g1');
      _expectRequest('POST', '/v1/groups/g1/leave');
    });

    test('groupPeopleList', () async {
      final api = _api(
        (r) => jsonBody(200, [
          ...twoHouseholds(),
          personJson('p5', name: null),
        ]),
      );
      final people = await api.people('g1');
      _expectRequest('GET', '/v1/groups/g1/people');
      expect(people[3].kind, PersonKind.dependent);
      expect(people[3].role, isNull);
      expect(people[3].guardianPersonId, 'p1');
      expect(people[3].weightPermille, 500);
      expect(people.last.isDeleted, isTrue);
    });

    test('groupDependentCreate', () async {
      final api = _api(
        (r) => jsonBody(201, personJson('p4', kind: 'dependent')),
      );
      await api.createDependent('g1', displayName: 'نیکا', weightPermille: 500);
      _expectRequest('POST', '/v1/groups/g1/dependents', {
        'display_name': 'نیکا',
        'weight_permille': 500,
      });
    });

    test('groupPersonUpdate', () async {
      final api = _api((r) => jsonBody(200, personJson('p2', role: 'admin')));
      final person = await api.updatePerson('g1', 'p2', {'role': 'admin'});
      _expectRequest('PATCH', '/v1/groups/g1/people/p2', {'role': 'admin'});
      expect(person.role, GroupRole.admin);
    });

    test('groupPersonRemove', () async {
      final api = _api((r) => jsonBody(204, null));
      await api.removePerson('g1', 'p2');
      _expectRequest('DELETE', '/v1/groups/g1/people/p2');
    });

    Map<String, Object?> requestJson(String id, {String kind = 'bearer'}) => {
      'id': id,
      'kind': kind,
      'person_id': 'p2',
      'to_person_id': 'p1',
      'requested_by_person_id': 'p2',
      'dependent_ids': ['p6'],
      'created_at': '2026-12-16T08:00:00Z',
      'expires_at': '2026-12-30T08:00:00Z',
    };

    test('groupBearerRequestsList, without rows of an unknown kind', () async {
      final api = _api(
        (r) => jsonBody(200, {
          'incoming': [requestJson('r1'), requestJson('r2', kind: 'loan')],
          'outgoing': [
            requestJson('r3', kind: 'guardian'),
            {'id': 'r4', 'kind': 'loan'},
          ],
        }),
      );
      final requests = await api.listBearerRequests('g1');
      _expectRequest('GET', '/v1/groups/g1/bearer-requests');
      expect(requests.incoming.single.id, 'r1');
      expect(requests.incoming.single.dependentIds, ['p6']);
      expect(requests.outgoing.single.kind, BearerRequestKind.guardian);
    });

    test('groupBearerRequestAccept', () async {
      final api = _api((r) => jsonBody(204, null));
      await api.acceptBearerRequest('g1', 'r1');
      _expectRequest('POST', '/v1/groups/g1/bearer-requests/r1/accept');
    });

    test('groupBearerRequestDecline', () async {
      final api = _api((r) => jsonBody(204, null));
      await api.declineBearerRequest('g1', 'r1');
      _expectRequest('POST', '/v1/groups/g1/bearer-requests/r1/decline');
    });

    test('groupBearerRequestCancel', () async {
      final api = _api((r) => jsonBody(204, null));
      await api.cancelBearerRequest('g1', 'r1');
      _expectRequest('DELETE', '/v1/groups/g1/bearer-requests/r1');
    });

    test('a person parses with and without a pending request', () {
      expect(Person.fromJson(personJson('p2')).bearerRequest, isNull);
      expect(
        Person.fromJson({...personJson('p2'), 'bearer_request': null})
            .bearerRequest,
        isNull,
      );
      final asked = Person.fromJson({
        ...personJson('p2'),
        'bearer_request': {
          'id': 'r1',
          'kind': 'bearer',
          'to_person_id': 'p1',
          'expires_at': '2026-12-30T08:00:00Z',
        },
      }).bearerRequest!;
      expect(asked.id, 'r1');
      expect(asked.kind, BearerRequestKind.bearer);
      expect(asked.toPersonId, 'p1');
      expect(asked.expiresAt, DateTime.utc(2026, 12, 30, 8));
      expect(
        Person.fromJson({
          ...personJson('p2'),
          'bearer_request': {'id': 'r1', 'kind': 'loan'},
        }).bearerRequest,
        isNull,
      );
    });

    test('groupInvitesList', () async {
      final api = _api(
        (r) => jsonBody(200, [
          inviteJson(uses: 2),
          inviteJson(id: 'i2', kind: 'phone', phone: '+989121112233'),
        ]),
      );
      final invites = await api.invites('g1');
      _expectRequest('GET', '/v1/groups/g1/invites');
      expect(invites.first.uses, 2);
      expect(invites.last.kind, InviteKind.phone);
      expect(invites.last.phone, '+989121112233');
    });

    test('groupInviteCreate', () async {
      final api = _api(
        (r) => jsonBody(201, {...inviteJson(), 'code': 'ABCDE-FGHJK'}),
      );
      final created = await api.createInvite('g1', maxUses: 5);
      _expectRequest('POST', '/v1/groups/g1/invites', {'max_uses': 5});
      expect(created.code, 'ABCDE-FGHJK');
      expect(created.invite.id, 'i1');
    });

    test('groupInviteRevoke', () async {
      final api = _api((r) => jsonBody(204, null));
      await api.revokeInvite('g1', 'i1');
      _expectRequest('DELETE', '/v1/groups/g1/invites/i1');
    });

    test('groupPhoneInviteCreate accepts the empty 202', () async {
      final api = _api((r) => jsonBody(202, null));
      await api.createPhoneInvite('g1', phone: '09121112233');
      _expectRequest('POST', '/v1/groups/g1/phone-invites', {
        'phone': '09121112233',
      });
    });

    test('meInvitesList', () async {
      final api = _api((r) => jsonBody(200, [myInviteJson(by: null)]));
      final invites = await api.myInvites();
      _expectRequest('GET', '/v1/me/invites');
      expect(invites.single.groupName, 'سفر شمال');
      expect(invites.single.invitedBy, isNull);
    });

    test('meInviteAccept', () async {
      final api = _api((r) => jsonBody(200, groupJson()));
      expect((await api.acceptMyInvite('m1')).id, 'g1');
      _expectRequest('POST', '/v1/me/invites/m1/accept');
    });

    test('meInviteDecline', () async {
      final api = _api((r) => jsonBody(204, null));
      await api.declineMyInvite('m1');
      _expectRequest('POST', '/v1/me/invites/m1/decline');
    });

    test('inviteCodePreview', () async {
      final api = _api(
        (r) => jsonBody(200, {
          'group_name': 'کوه',
          'member_count': 4,
          'expires_at': '2026-12-01T00:00:00Z',
          'already_member': true,
        }),
      );
      final preview = await api.previewInvite('ABCDEFGHJK');
      _expectRequest('POST', '/v1/invites/preview', {'code': 'ABCDEFGHJK'});
      expect(preview.memberCount, 4);
      expect(preview.alreadyMember, isTrue);
    });

    test('inviteCodeAccept', () async {
      final api = _api((r) => jsonBody(200, groupJson()));
      await api.acceptInvite('ABCDEFGHJK');
      _expectRequest('POST', '/v1/invites/accept', {'code': 'ABCDEFGHJK'});
    });
  });

  group('errors', () {
    Future<ApiException> failure(Future<Object?> Function() call) async {
      try {
        await call();
      } on ApiException catch (e) {
        return e;
      }
      fail('expected an ApiException');
    }

    final l10n = AppLocalizationsFa();

    for (final (status, wire, code) in [
      (400, 'invalid_group_name', ApiErrorCode.invalidGroupName),
      (400, 'invalid_field', ApiErrorCode.invalidField),
      (400, 'invalid_person', ApiErrorCode.invalidPerson),
      (400, 'invalid_display_name', ApiErrorCode.invalidDisplayName),
      (400, 'invalid_phone', ApiErrorCode.invalidPhone),
      (401, 'unauthenticated', ApiErrorCode.unauthenticated),
      (403, 'not_admin', ApiErrorCode.notAdmin),
      (403, 'bearer_not_allowed', ApiErrorCode.bearerNotAllowed),
      (403, 'guardian_not_allowed', ApiErrorCode.guardianNotAllowed),
      (404, 'not_found', ApiErrorCode.notFound),
      (404, 'invalid_invite', ApiErrorCode.invalidInvite),
      (409, 'last_admin', ApiErrorCode.lastAdmin),
      (409, 'bearer_chain', ApiErrorCode.bearerChain),
      (409, 'limit_reached', ApiErrorCode.limitReached),
      (409, 'request_closed', ApiErrorCode.requestClosed),
      (409, 'request_declined', ApiErrorCode.requestDeclined),
      (409, 'balance_not_zero', ApiErrorCode.balanceNotZero),
      (429, 'rate_limited', ApiErrorCode.rateLimited),
      (503, 'unavailable', ApiErrorCode.unavailable),
    ]) {
      test('$wire has its own code and message', () async {
        final api = _api((r) => errorBody(status, wire));
        final e = await failure(() => api.group('g1'));
        expect(e.code, code);
        expect(e.statusCode, status);
        expect(authErrorText(l10n, e), isNot(l10n.errorUnknown));
      });
    }

    test('429 keeps Retry-After', () async {
      final api = _api(
        (r) => errorBody(
          429,
          'rate_limited',
          headers: {
            'retry-after': ['90'],
          },
        ),
      );
      final e = await failure(() => api.previewInvite('ABCDEFGHJK'));
      expect(e.retryAfterSeconds, 90);
    });

    test('422 is a validation error', () async {
      final api = _api((r) => jsonBody(422, {'detail': <Object>[]}));
      final e = await failure(() => api.createGroup(name: ''));
      expect(e.code, ApiErrorCode.validation);
    });

    test('empty-answer calls report errors too', () async {
      final api = _api((r) => errorBody(409, 'last_admin'));
      final e = await failure(() => api.leaveGroup('g1'));
      expect(e.code, ApiErrorCode.lastAdmin);
    });

    test('an answer of the wrong shape is an unknown error', () async {
      for (final body in [
        null,
        <String, Object?>{'id': 1},
        groupJson(role: 'owner'),
      ]) {
        final api = _api((r) => jsonBody(200, body));
        final e = await failure(() => api.group('g1'));
        expect(e.code, ApiErrorCode.unknown);
      }
    });
  });

  test('the client sends the bearer token and refreshes it', () async {
    final adapter = FakeAdapter((r) {
      if (r.path == '/v1/auth/refresh') {
        return jsonBody(200, {'tokens': tokensJson(access: 'access-2')});
      }
      return r.authorization == 'Bearer access-2'
          ? jsonBody(200, <Object>[])
          : errorBody(401, 'unauthenticated');
    });
    final container = ProviderContainer(
      overrides: fakeBackendOverrides(
        adapter,
        kv: MemoryKeyValueStore({'refresh_token': 'odr1_stored'}),
      ),
    );
    addTearDown(container.dispose);
    container.read(sessionStoreProvider).accessToken = 'access-1';

    await container.read(groupsApiProvider).groups();

    expect(adapter.requests.last.authorization, 'Bearer access-2');
    expect(adapter.count('/v1/auth/refresh'), 1);
  });
}
