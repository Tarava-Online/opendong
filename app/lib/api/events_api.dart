import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';

import 'api_error.dart';
import 'event_models.dart';

/// Typed client for the `events` tag of the contract. Every failure is thrown
/// as an [ApiException]. The [Dio] must carry the auth interceptor.
class EventsApi {
  EventsApi(this._dio);

  final Dio _dio;

  /// One page of the events the caller may see, newest start first. An empty
  /// [phases] means all of them.
  Future<EventPage> events(
    String groupId, {
    List<EventPhase> phases = const [],
    int? limit,
    String? cursor,
  }) => _guard(() async {
    final response = await _dio.request<Object?>(
      _events(groupId),
      queryParameters: {
        if (phases.isNotEmpty) 'phase': [for (final p in phases) p.name],
        'limit': ?limit,
        'cursor': ?cursor,
      },
      // `phase=a&phase=b`.
      options: Options(method: 'GET', listFormat: ListFormat.multi),
    );
    return EventPage([
      for (final item in _decode(response.data)! as List)
        EventSummary.fromJson(Map<String, Object?>.from(item as Map)),
    ], nextCursor: response.headers.value('next-cursor'));
  });

  /// A new draft. Without [attendees] the server adds everyone in the group.
  /// [fields] holds `name`, `start_date` and the optional fields that are set.
  Future<EventDetail> createEvent(
    String groupId,
    Map<String, Object> fields, {
    List<AttendeeInput>? attendees,
  }) => _detail('POST', _events(groupId), {
    ...fields,
    if (attendees != null)
      'attendees': [for (final a in attendees) a.toJson()],
  });

  Future<EventDetail> event(String groupId, String eventId) =>
      _detail('GET', _event(groupId, eventId));

  /// Changes only the fields present in [changes]; null clears an optional one.
  Future<EventDetail> updateEvent(
    String groupId,
    String eventId,
    Map<String, Object?> changes,
  ) => _detail('PATCH', _event(groupId, eventId), changes);

  /// Sets or replaces the cover image. The file name is a fixed one and says
  /// nothing about the original file.
  Future<EventDetail> setCover(
    String groupId,
    String eventId,
    Uint8List bytes,
  ) => _object(
    'PUT',
    '${_event(groupId, eventId)}/cover',
    EventDetail.fromJson,
    FormData.fromMap({
      'file': MultipartFile.fromBytes(bytes, filename: 'cover'),
    }),
    const Duration(minutes: 2),
  );

  Future<EventDetail> deleteCover(String groupId, String eventId) =>
      _detail('DELETE', '${_event(groupId, eventId)}/cover');

  /// Drafts only.
  Future<void> deleteEvent(String groupId, String eventId) =>
      _empty('DELETE', _event(groupId, eventId));

  Future<EventDetail> publish(String groupId, String eventId) =>
      _detail('POST', '${_event(groupId, eventId)}/publish');

  Future<EventDetail> cancel(String groupId, String eventId) =>
      _detail('POST', '${_event(groupId, eventId)}/cancel');

  Future<EventDetail> finalize(String groupId, String eventId) =>
      _detail('POST', '${_event(groupId, eventId)}/finalize');

  /// No body in the answer: the caller may no longer see the event.
  Future<void> transferOrganizer(
    String groupId,
    String eventId,
    String personId,
  ) => _empty('PUT', '${_event(groupId, eventId)}/organizer', {
    'organizer_person_id': personId,
  });

  /// The complete new set; an omitted override is cleared.
  Future<EventDetail> replaceAttendees(
    String groupId,
    String eventId,
    List<AttendeeInput> attendees,
  ) => _detail('PUT', '${_event(groupId, eventId)}/attendees', {
    'attendees': [for (final a in attendees) a.toJson()],
  });

  /// Changes only the fields present in [changes] (`weight_permille`,
  /// `bearer_person_id`); null clears an override.
  Future<EventAttendee> updateAttendee(
    String groupId,
    String eventId,
    String personId,
    Map<String, Object?> changes,
  ) => _object(
    'PATCH',
    '${_event(groupId, eventId)}/attendees/${Uri.encodeComponent(personId)}',
    EventAttendee.fromJson,
    changes,
  );

  Future<EventGuest> createGuest(
    String groupId,
    String eventId, {
    required String displayName,
    required int weightPermille,
    required GuestMode mode,
    String? sponsorPersonId,
  }) => _object(
    'POST',
    '${_event(groupId, eventId)}/guests',
    EventGuest.fromJson,
    {
      'display_name': displayName,
      'weight_permille': weightPermille,
      'mode': mode.name,
      'sponsor_person_id': ?sponsorPersonId,
    },
  );

  /// Changes only the fields present in [changes] (`display_name`,
  /// `weight_permille`, `mode`, `sponsor_person_id`).
  Future<EventGuest> updateGuest(
    String groupId,
    String eventId,
    String guestId,
    Map<String, Object?> changes,
  ) => _object(
    'PATCH',
    _guest(groupId, eventId, guestId),
    EventGuest.fromJson,
    changes,
  );

  Future<void> deleteGuest(String groupId, String eventId, String guestId) =>
      _empty('DELETE', _guest(groupId, eventId, guestId));

  static String _events(String groupId) =>
      '/v1/groups/${Uri.encodeComponent(groupId)}/events';

  static String _event(String groupId, String eventId) =>
      '${_events(groupId)}/${Uri.encodeComponent(eventId)}';

  static String _guest(String groupId, String eventId, String guestId) =>
      '${_event(groupId, eventId)}/guests/${Uri.encodeComponent(guestId)}';

  Future<EventDetail> _detail(String method, String path, [Object? data]) =>
      _object(method, path, EventDetail.fromJson, data);

  Future<T> _object<T>(
    String method,
    String path,
    T Function(Map<String, Object?>) parse, [
    Object? data,
    Duration? sendTimeout,
  ]) => _guard(() async {
    final response = await _dio.request<Object?>(
      path,
      data: data,
      options: Options(method: method, sendTimeout: sendTimeout),
    );
    return parse(Map<String, Object?>.from(_decode(response.data)! as Map));
  });

  Future<void> _empty(String method, String path, [Object? data]) =>
      _guard(() async {
        await _dio.request<Object?>(
          path,
          data: data,
          options: Options(method: method),
        );
      });

  /// The decoded JSON body, null when the response has none.
  static Object? _decode(Object? body) {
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
