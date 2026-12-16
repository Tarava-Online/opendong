/// Wire models of the `events` tag of `contract/openapi.yaml`.
///
/// They hold names and places: no `toString` on purpose, and nothing of them is
/// ever written to disk.
library;

import 'group_models.dart';

/// A contract `date` ("2026-11-25") as midnight UTC: a calendar day without a
/// timezone.
DateTime parseDay(String value) {
  final match = RegExp(r'^(\d{4})-(\d{2})-(\d{2})$').firstMatch(value);
  if (match == null) throw const FormatException('not a date');
  return DateTime.utc(
    int.parse(match[1]!),
    int.parse(match[2]!),
    int.parse(match[3]!),
  );
}

String wireDay(DateTime day) =>
    '${day.year.toString().padLeft(4, '0')}-'
    '${day.month.toString().padLeft(2, '0')}-'
    '${day.day.toString().padLeft(2, '0')}';

DateTime _instant(Object? value) => DateTime.parse(value! as String);

DateTime? _optionalInstant(Object? value) =>
    value == null ? null : _instant(value);

List<T> _objects<T>(
  Object? value,
  T Function(Map<String, Object?>) parse,
) => [
  for (final item in value! as List)
    parse(Map<String, Object?>.from(item as Map)),
];

/// `EventStatus`.
enum EventStatus {
  draft,
  scheduled,
  cancelled,
  finalized,
  settled;

  static EventStatus fromWire(Object? value) => values.firstWhere(
    (v) => v.name == value,
    orElse: () => throw const FormatException('unknown status'),
  );
}

/// `EventPhase`: derived by the server from the status and today's date.
enum EventPhase {
  draft,
  upcoming,
  active,
  past,
  cancelled,
  finalized,
  settled;

  static EventPhase fromWire(Object? value) => values.firstWhere(
    (v) => v.name == value,
    orElse: () => throw const FormatException('unknown phase'),
  );
}

/// `GuestMode`.
enum GuestMode {
  self,
  sponsor,
  shared;

  static GuestMode fromWire(Object? value) => values.firstWhere(
    (v) => v.name == value,
    orElse: () => throw const FormatException('unknown guest mode'),
  );
}

/// `AttendeeInput`: an omitted override means "the live group value".
class AttendeeInput {
  const AttendeeInput(this.personId, {this.weightPermille, this.bearerPersonId});

  final String personId;
  final int? weightPermille;
  final String? bearerPersonId;

  Map<String, Object> toJson() => {
    'person_id': personId,
    'weight_permille': ?weightPermille,
    'bearer_person_id': ?bearerPersonId,
  };
}

/// `EventAttendee`. [weightPermille] and [bearerPersonId] are the effective
/// values (the snapshot once [frozen]).
class EventAttendee {
  const EventAttendee({
    required this.id,
    required this.personId,
    required this.kind,
    required this.displayName,
    required this.weightPermille,
    required this.bearerPersonId,
    required this.weightOverridePermille,
    required this.bearerOverridePersonId,
    required this.frozen,
  });

  factory EventAttendee.fromJson(Map<String, Object?> json) => EventAttendee(
    id: json['id']! as String,
    personId: json['person_id']! as String,
    kind: PersonKind.fromWire(json['kind']),
    displayName: json['display_name'] as String?,
    weightPermille: json['weight_permille']! as int,
    bearerPersonId: json['bearer_person_id']! as String,
    weightOverridePermille: json['weight_override_permille'] as int?,
    bearerOverridePersonId: json['bearer_override_person_id'] as String?,
    frozen: json['frozen']! as bool,
  );

  final String id;
  final String personId;
  final PersonKind kind;

  /// Null only for a member whose account was deleted.
  final String? displayName;
  final int weightPermille;
  final String bearerPersonId;
  final int? weightOverridePermille;
  final String? bearerOverridePersonId;
  final bool frozen;

  /// The same attendance, overrides kept, as `PUT attendees` wants it.
  AttendeeInput toInput() => AttendeeInput(
    personId,
    weightPermille: weightOverridePermille,
    bearerPersonId: bearerOverridePersonId,
  );
}

/// `EventGuest`.
class EventGuest {
  const EventGuest({
    required this.id,
    required this.displayName,
    required this.weightPermille,
    required this.mode,
    required this.sponsorPersonId,
  });

  factory EventGuest.fromJson(Map<String, Object?> json) => EventGuest(
    id: json['id']! as String,
    displayName: json['display_name']! as String,
    weightPermille: json['weight_permille']! as int,
    mode: GuestMode.fromWire(json['mode']),
    sponsorPersonId: json['sponsor_person_id'] as String?,
  );

  final String id;
  final String displayName;
  final int weightPermille;
  final GuestMode mode;

  /// Set exactly when [mode] is [GuestMode.sponsor].
  final String? sponsorPersonId;
}

/// `EventCapabilities`: what the caller may do now.
class EventCapabilities {
  const EventCapabilities({
    required this.canManage,
    required this.canEdit,
    required this.canPublish,
    required this.canCancel,
    required this.canFinalize,
    required this.canDelete,
    this.canReopen = false,
    this.canEditCover = false,
    this.canRemoveCover = false,
  });

  factory EventCapabilities.fromJson(Map<String, Object?> json) =>
      EventCapabilities(
        canManage: json['can_manage']! as bool,
        canEdit: json['can_edit']! as bool,
        canPublish: json['can_publish']! as bool,
        canCancel: json['can_cancel']! as bool,
        canFinalize: json['can_finalize']! as bool,
        canDelete: json['can_delete']! as bool,
        // Since 0.4.0; an older server does not send it.
        canReopen: json['can_reopen'] as bool? ?? false,
        canEditCover: json['can_edit_cover'] as bool? ?? false,
        // An older server does not send it: removing came with editing.
        canRemoveCover:
            json['can_remove_cover'] as bool? ??
            json['can_edit_cover'] as bool? ??
            false,
      );

  final bool canManage;
  final bool canEdit;
  final bool canPublish;
  final bool canCancel;
  final bool canFinalize;
  final bool canDelete;

  /// A finalized event may be reopened; the server can still refuse (409).
  final bool canReopen;

  /// May set or replace the cover image.
  final bool canEditCover;

  /// May remove the cover image, also where it may not be set (cancelled).
  final bool canRemoveCover;
}

/// One of the first attendees of an event, as shown on its card.
class AttendeePreview {
  const AttendeePreview({
    required this.personId,
    required this.displayName,
    required this.avatarUrl,
  });

  factory AttendeePreview.fromJson(Map<String, Object?> json) =>
      AttendeePreview(
        personId: json['person_id']! as String,
        displayName: json['display_name'] as String?,
        avatarUrl: json['avatar_url'] as String?,
      );

  final String personId;

  /// Null only for a member whose account was deleted.
  final String? displayName;

  /// Short-lived presigned URL.
  final String? avatarUrl;
}

/// `EventSummary`.
class EventSummary {
  EventSummary.fromJson(Map<String, Object?> json)
    : id = json['id']! as String,
      name = json['name']! as String,
      status = EventStatus.fromWire(json['status']),
      phase = EventPhase.fromWire(json['phase']),
      startDate = parseDay(json['start_date']! as String),
      endDate = json['end_date'] == null
          ? null
          : parseDay(json['end_date']! as String),
      startTime = json['start_time'] as String?,
      locationLabel = json['location_label'] as String?,
      organizerPersonId = json['organizer_person_id']! as String,
      attendeeCount = json['attendee_count']! as int,
      guestCount = json['guest_count']! as int,
      iAmAttending = json['i_am_attending']! as bool,
      // The fields below are newer: an older server does not send them.
      coverUrl = json['cover_url'] as String?,
      expenseTotal = json['expense_total'] as int? ?? 0,
      weightTotalPermille = json['weight_total_permille'] as int? ?? 0,
      attendeePreview = json['attendee_preview'] == null
          ? const []
          : _objects(json['attendee_preview'], AttendeePreview.fromJson),
      myNet = json['my_net'] as int?,
      recentFileTimes = [
        for (final time in json['recent_file_times'] as List? ?? const [])
          DateTime.parse(time as String),
      ];

  final String id;
  final String name;
  final EventStatus status;
  final EventPhase phase;
  final DateTime startDate;

  /// Null for a one-day event.
  final DateTime? endDate;

  /// "HH:MM", informational only.
  final String? startTime;
  final String? locationLabel;
  final String organizerPersonId;
  final int attendeeCount;
  final int guestCount;
  final bool iAmAttending;

  /// Short-lived presigned URL of the cover image.
  final String? coverUrl;

  /// Toman, the live expenses.
  final int expenseTotal;

  /// Attendees and guests together; 0 when unknown.
  final int weightTotalPermille;

  /// At most four attendees.
  final List<AttendeePreview> attendeePreview;

  /// Paid minus charged for the caller, once finalized; null otherwise.
  final int? myNet;

  /// When the newest shared files of others were added; at most
  /// [maxRecentFiles], which then means "that many or more".
  final List<DateTime> recentFileTimes;

  static const maxRecentFiles = 20;
}

/// `EventDetail`.
class EventDetail extends EventSummary {
  EventDetail.fromJson(super.json)
    : latitude = (json['latitude'] as num?)?.toDouble(),
      longitude = (json['longitude'] as num?)?.toDouble(),
      attendees = _objects(json['attendees'], EventAttendee.fromJson),
      guests = _objects(json['guests'], EventGuest.fromJson),
      capabilities = EventCapabilities.fromJson(
        Map<String, Object?>.from(json['capabilities']! as Map),
      ),
      createdAt = _instant(json['created_at']),
      updatedAt = _instant(json['updated_at']),
      publishedAt = _optionalInstant(json['published_at']),
      cancelledAt = _optionalInstant(json['cancelled_at']),
      finalizedAt = _optionalInstant(json['finalized_at']),
      super.fromJson();

  /// Both set or both null.
  final double? latitude;
  final double? longitude;
  final List<EventAttendee> attendees;
  final List<EventGuest> guests;
  final EventCapabilities capabilities;
  final DateTime createdAt;
  final DateTime updatedAt;
  final DateTime? publishedAt;
  final DateTime? cancelledAt;
  final DateTime? finalizedAt;

  /// Weights and bearers no longer follow the group.
  bool get isFrozen =>
      status == EventStatus.finalized || status == EventStatus.settled;
}

/// One page of `eventsList`.
class EventPage {
  const EventPage(this.events, {this.nextCursor});

  final List<EventSummary> events;

  /// The `Next-Cursor` header; null on the last page.
  final String? nextCursor;
}
