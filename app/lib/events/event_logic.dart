/// Event rules the app needs to show the right choices (ADR-0005). The server
/// decides; nothing here is a security check.
library;

import '../api/event_models.dart';
import '../api/group_models.dart';

/// The segments of the event list.
enum EventFilter {
  current([EventPhase.upcoming, EventPhase.active]),
  past([EventPhase.past]),
  drafts([EventPhase.draft]),
  closed([EventPhase.cancelled, EventPhase.finalized, EventPhase.settled]);

  const EventFilter(this.phases);

  final List<EventPhase> phases;
}

/// The entries of the event menu.
enum EventAction {
  edit,
  publish,
  cancel,
  finalize,
  reopen,
  cover,
  removeCover,
  transfer,
  delete,
}

/// What the menu offers: exactly what the capability fields allow. Without a
/// cover ([hasCover]) there is nothing to remove.
List<EventAction> eventActions(
  EventCapabilities may, {
  bool hasCover = false,
}) => [
  if (may.canEdit) EventAction.edit,
  if (may.canPublish) EventAction.publish,
  if (may.canFinalize) EventAction.finalize,
  if (may.canReopen) EventAction.reopen,
  // Otherwise the cover is changed in the edit form.
  if (may.canEditCover && !may.canEdit) EventAction.cover,
  if (hasCover && may.canRemoveCover && !may.canEditCover)
    EventAction.removeCover,
  if (may.canEdit) EventAction.transfer,
  if (may.canCancel) EventAction.cancel,
  if (may.canDelete) EventAction.delete,
];

/// Attendees and guests may be changed.
bool canEditParticipants(EventDetail event) =>
    event.capabilities.canEdit &&
    !event.isFrozen &&
    !event.attendees.any((a) => a.frozen);

/// The attendees whose share one person pays.
class AttendeeHousehold {
  AttendeeHousehold(this.bearerPersonId);

  final String bearerPersonId;

  /// The bearer first, when attending.
  final List<EventAttendee> attendees = [];

  bool get bearerAttends =>
      attendees.any((a) => a.personId == bearerPersonId);
}

/// Groups by the **effective** bearer, keeping the server's order.
List<AttendeeHousehold> groupAttendees(List<EventAttendee> attendees) {
  final households = <String, AttendeeHousehold>{};
  for (final attendee in attendees) {
    final household = households.putIfAbsent(
      attendee.bearerPersonId,
      () => AttendeeHousehold(attendee.bearerPersonId),
    );
    if (attendee.personId == attendee.bearerPersonId) {
      household.attendees.insert(0, attendee);
    } else {
      household.attendees.add(attendee);
    }
  }
  return households.values.toList();
}

/// Active members who bear their own share, attending or not.
List<Person> eligibleEventBearers(List<Person> people) => [
  for (final p in people)
    if (p.isMember && !p.isDeleted && p.bearsOwnShare) p,
];

/// Who can be set as the bearer override of [personId] (ADR-0017): the attendee
/// themself, a dependent's guardian, the attendee's live bearer and the caller,
/// as far as they can bear a share. [current], the override as stored, stays
/// whoever it names: only a change is judged.
List<Person> overrideBearers(
  List<Person> people, {
  required String personId,
  required String? myPersonId,
  required String? current,
}) {
  final person = people.where((p) => p.id == personId).firstOrNull;
  final allowed = {
    personId,
    person?.guardianPersonId,
    person?.bearerPersonId,
    myPersonId,
  };
  final eligible = {for (final p in eligibleEventBearers(people)) p.id};
  return [
    for (final p in people)
      if (p.id == current || (eligible.contains(p.id) && allowed.contains(p.id)))
        p,
  ];
}

/// Eligible bearers who attend this event.
List<Person> eligibleSponsors(List<Person> people, EventDetail event) {
  final attending = {for (final a in event.attendees) a.personId};
  return [
    for (final p in eligibleEventBearers(people))
      if (attending.contains(p.id)) p,
  ];
}

/// Attending members with an account, other than the present organizer.
List<EventAttendee> organizerCandidates(EventDetail event) => [
  for (final a in event.attendees)
    if (a.kind == PersonKind.member &&
        a.displayName != null &&
        a.personId != event.organizerPersonId)
      a,
];

const int kEventNameMaxLength = 64;
const int kLocationLabelMaxLength = 120;
const int kEventMaxSpanDays = 90;
final DateTime kFirstEventDay = DateTime.utc(2000);
final DateTime kLastEventDay = DateTime.utc(2100, 12, 31);

/// Control characters, bidirectional controls and the BOM. ZWNJ and ZWJ are
/// allowed.
bool _forbidden(int rune) =>
    rune < 0x20 ||
    (rune >= 0x7F && rune <= 0x9F) ||
    rune == 0x061C ||
    rune == 0x200E ||
    rune == 0x200F ||
    (rune >= 0x202A && rune <= 0x202E) ||
    (rune >= 0x2066 && rune <= 0x2069) ||
    rune == 0xFEFF;

/// 1 to [max] code points after trimming, without forbidden characters.
bool isValidEventText(String value, int max) {
  final text = value.trim();
  return text.isNotEmpty &&
      text.runes.length <= max &&
      !text.runes.any(_forbidden);
}

enum DateProblem { outOfRange, endBeforeStart, tooLong }

DateProblem? checkEventDates(DateTime start, DateTime? end) {
  bool outside(DateTime d) =>
      d.isBefore(kFirstEventDay) || d.isAfter(kLastEventDay);
  if (outside(start) || (end != null && outside(end))) {
    return DateProblem.outOfRange;
  }
  if (end == null) return null;
  if (end.isBefore(start)) return DateProblem.endBeforeStart;
  return end.difference(start).inDays > kEventMaxSpanDays
      ? DateProblem.tooLong
      : null;
}

/// Today in `Asia/Tehran` (UTC+03:30, no daylight saving).
DateTime tehranToday([DateTime? now]) {
  final local = (now ?? DateTime.now()).toUtc().add(
    const Duration(hours: 3, minutes: 30),
  );
  return DateTime.utc(local.year, local.month, local.day);
}

/// A WGS84 point with the six decimals the server keeps.
class MapPoint {
  MapPoint(double latitude, double longitude)
    : latitude = _six(latitude.clamp(-90, 90).toDouble()),
      longitude = _six(longitude.clamp(-180, 180).toDouble());

  final double latitude;
  final double longitude;

  static double _six(double v) => double.parse(v.toStringAsFixed(6));

  /// Null unless both are present.
  static MapPoint? of(double? latitude, double? longitude) =>
      latitude == null || longitude == null
      ? null
      : MapPoint(latitude, longitude);

  @override
  bool operator ==(Object other) =>
      other is MapPoint &&
      other.latitude == latitude &&
      other.longitude == longitude;

  @override
  int get hashCode => Object.hash(latitude, longitude);
}

/// The `geo:` URI of a place, or null when there is nothing to show.
Uri? mapsUri({String? label, MapPoint? point}) {
  // Parentheses delimit the name in a `geo:` query.
  final name = label == null
      ? null
      : Uri.encodeComponent(label)
            .replaceAll('(', '%28')
            .replaceAll(')', '%29');
  if (point != null) {
    final at = '${point.latitude},${point.longitude}';
    return Uri.parse('geo:$at?q=$at${name == null ? '' : '($name)'}');
  }
  return name == null ? null : Uri.parse('geo:0,0?q=$name');
}

/// "HH:MM" from hours and minutes.
String wireTime(int hour, int minute) =>
    '${hour.toString().padLeft(2, '0')}:${minute.toString().padLeft(2, '0')}';

/// The hour and minute of a contract time, or null.
(int, int)? parseTime(String? value) {
  final match = RegExp(
    r'^([01][0-9]|2[0-3]):([0-5][0-9])$',
  ).firstMatch(value ?? '');
  if (match == null) return null;
  return (int.parse(match[1]!), int.parse(match[2]!));
}
