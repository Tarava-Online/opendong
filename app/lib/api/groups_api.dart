import 'dart:convert';

import 'package:dio/dio.dart';

import 'api_error.dart';
import 'group_models.dart';

/// Typed client for the `groups` tag of the contract. Every failure is thrown
/// as an [ApiException]. The [Dio] must carry the auth interceptor.
class GroupsApi {
  GroupsApi(this._dio);

  final Dio _dio;

  /// Active memberships, oldest join first.
  Future<List<Group>> groups() => _list('/v1/groups', Group.fromJson);

  Future<Group> createGroup({required String name, int? myWeightPermille}) =>
      _object('POST', '/v1/groups', Group.fromJson, {
        'name': name,
        'my_weight_permille': ?myWeightPermille,
      });

  Future<Group> group(String groupId) =>
      _object('GET', _group(groupId), Group.fromJson);

  /// Changes only the fields present in [changes] (`name`,
  /// `custodian_person_id`); a null custodian clears it.
  Future<Group> updateGroup(String groupId, Map<String, String?> changes) =>
      _object('PATCH', _group(groupId), Group.fromJson, changes);

  Future<void> leaveGroup(String groupId) =>
      _empty('POST', '${_group(groupId)}/leave');

  /// Active members and dependents.
  Future<List<Person>> people(String groupId) =>
      _list('${_group(groupId)}/people', Person.fromJson);

  Future<Person> createDependent(
    String groupId, {
    required String displayName,
    required int weightPermille,
    String? guardianPersonId,
  }) => _object('POST', '${_group(groupId)}/dependents', Person.fromJson, {
    'display_name': displayName,
    'weight_permille': weightPermille,
    'guardian_person_id': ?guardianPersonId,
  });

  /// Changes only the fields present in [changes] (`display_name`,
  /// `weight_permille`, `bearer_person_id`, `role`, `guardian_person_id`).
  Future<Person> updatePerson(
    String groupId,
    String personId,
    Map<String, Object> changes,
  ) => _object(
    'PATCH',
    _person(groupId, personId),
    Person.fromJson,
    changes,
  );

  Future<void> removePerson(String groupId, String personId) =>
      _empty('DELETE', _person(groupId, personId));

  /// The caller's pending payer and guardian requests, both directions.
  Future<BearerRequests> listBearerRequests(String groupId) => _object(
    'GET',
    '${_group(groupId)}/bearer-requests',
    BearerRequests.fromJson,
  );

  Future<void> acceptBearerRequest(String groupId, String requestId) =>
      _empty('POST', '${_bearerRequest(groupId, requestId)}/accept');

  Future<void> declineBearerRequest(String groupId, String requestId) =>
      _empty('POST', '${_bearerRequest(groupId, requestId)}/decline');

  Future<void> cancelBearerRequest(String groupId, String requestId) =>
      _empty('DELETE', _bearerRequest(groupId, requestId));

  /// Active invites, newest first (admins only).
  Future<List<Invite>> invites(String groupId) =>
      _list('${_group(groupId)}/invites', Invite.fromJson);

  Future<InviteCreated> createInvite(String groupId, {int? maxUses}) => _object(
    'POST',
    '${_group(groupId)}/invites',
    InviteCreated.fromJson,
    {'max_uses': ?maxUses},
  );

  Future<void> revokeInvite(String groupId, String inviteId) => _empty(
    'DELETE',
    '${_group(groupId)}/invites/${Uri.encodeComponent(inviteId)}',
  );

  /// Always 202 with no body, whether or not the number has an account.
  Future<void> createPhoneInvite(String groupId, {required String phone}) =>
      _empty('POST', '${_group(groupId)}/phone-invites', {'phone': phone});

  /// Pending phone invites to the user's own number, newest first.
  Future<List<PhoneInviteForMe>> myInvites() =>
      _list('/v1/me/invites', PhoneInviteForMe.fromJson);

  Future<Group> acceptMyInvite(String inviteId) => _object(
    'POST',
    '/v1/me/invites/${Uri.encodeComponent(inviteId)}/accept',
    Group.fromJson,
  );

  Future<void> declineMyInvite(String inviteId) => _empty(
    'POST',
    '/v1/me/invites/${Uri.encodeComponent(inviteId)}/decline',
  );

  Future<InvitePreview> previewInvite(String code) => _object(
    'POST',
    '/v1/invites/preview',
    InvitePreview.fromJson,
    {'code': code},
  );

  Future<Group> acceptInvite(String code) =>
      _object('POST', '/v1/invites/accept', Group.fromJson, {'code': code});

  static String _group(String groupId) =>
      '/v1/groups/${Uri.encodeComponent(groupId)}';

  static String _person(String groupId, String personId) =>
      '${_group(groupId)}/people/${Uri.encodeComponent(personId)}';

  static String _bearerRequest(String groupId, String requestId) =>
      '${_group(groupId)}/bearer-requests/${Uri.encodeComponent(requestId)}';

  Future<T> _object<T>(
    String method,
    String path,
    T Function(Map<String, Object?>) parse, [
    Object? data,
  ]) => _guard(() async {
    final body = await _request(method, path, data);
    return parse(Map<String, Object?>.from(body! as Map));
  });

  Future<List<T>> _list<T>(
    String path,
    T Function(Map<String, Object?>) parse,
  ) => _guard(() async {
    final body = await _request('GET', path);
    return [
      for (final item in body! as List)
        parse(Map<String, Object?>.from(item as Map)),
    ];
  });

  Future<void> _empty(String method, String path, [Object? data]) =>
      _guard(() async {
        await _request(method, path, data);
      });

  /// The decoded JSON body, null when the response has none.
  Future<Object?> _request(String method, String path, [Object? data]) async {
    final response = await _dio.request<Object?>(
      path,
      data: data,
      options: Options(method: method),
    );
    final body = response.data;
    if (body is! String) return body;
    return body.isEmpty ? null : jsonDecode(body);
  }

  /// Turns every failure into an [ApiException].
  Future<T> _guard<T>(Future<T> Function() operation) async {
    try {
      return await operation();
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    } on FormatException {
      throw const ApiException(ApiErrorCode.unknown);
    } on TypeError {
      throw const ApiException(ApiErrorCode.unknown);
    }
  }
}
