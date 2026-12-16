Map<String, Object?> attendeeJson(
  String personId, {
  String? name = 'کسی',
  String kind = 'member',
  int weight = 1000,
  String? bearer,
  int? weightOverride,
  String? bearerOverride,
  bool frozen = false,
}) => {
  'id': 'a-$personId',
  'person_id': personId,
  'kind': kind,
  'display_name': name,
  'weight_permille': weight,
  'bearer_person_id': bearer ?? personId,
  'weight_override_permille': weightOverride,
  'bearer_override_person_id': bearerOverride,
  'frozen': frozen,
};

/// Ali (p1) with Sara (p3) and Nika (p4); Reza (p2) stays at home.
List<Map<String, Object?>> threeAttendees({bool frozen = false}) => [
  attendeeJson('p1', name: 'علی', frozen: frozen),
  attendeeJson('p3', name: 'سارا', bearer: 'p1', frozen: frozen),
  attendeeJson(
    'p4',
    name: 'نیکا',
    kind: 'dependent',
    weight: 500,
    bearer: 'p1',
    frozen: frozen,
  ),
];

Map<String, Object?> guestJson({
  String id = 'x1',
  String name = 'مینا',
  int weight = 1000,
  String mode = 'self',
  String? sponsor,
}) => {
  'id': id,
  'display_name': name,
  'weight_permille': weight,
  'mode': mode,
  'sponsor_person_id': sponsor,
};

Map<String, Object?> eventSummaryJson({
  String id = 'e1',
  String name = 'کوه توچال',
  String status = 'scheduled',
  String? phase,
  String start = '2026-12-01',
  String? end,
  String? time,
  String? location,
  String organizer = 'p1',
  int attendees = 3,
  int guests = 0,
  String? cover,
  int expenseTotal = 0,
  int weightTotal = 0,
  List<Map<String, Object?>> preview = const [],
  int? myNet,
  List<String> recentFiles = const [],
}) => {
  'id': id,
  'name': name,
  'status': status,
  'phase': phase ?? (status == 'scheduled' ? 'upcoming' : status),
  'start_date': start,
  'end_date': end,
  'start_time': time,
  'location_label': location,
  'organizer_person_id': organizer,
  'attendee_count': attendees,
  'guest_count': guests,
  'i_am_attending': true,
  'cover_url': cover,
  'expense_total': expenseTotal,
  'weight_total_permille': weightTotal,
  'attendee_preview': preview,
  'my_net': myNet,
  'recent_file_times': recentFiles,
};

Map<String, Object?> previewJson(
  String personId, {
  String? name = 'کسی',
  String? avatar,
}) => {'person_id': personId, 'display_name': name, 'avatar_url': avatar};

/// What an organizer may do in [status] (`started`: finalize is offered).
Map<String, Object?> capabilitiesJson(
  String status, {
  bool manage = true,
  bool started = true,
}) {
  final open = status == 'draft' || status == 'scheduled';
  return {
    'can_manage': manage,
    'can_edit': manage && open,
    'can_publish': manage && status == 'draft',
    'can_cancel': manage && open,
    'can_finalize': manage && status == 'scheduled' && started,
    'can_delete': manage && status == 'draft',
    'can_reopen': manage && status == 'finalized',
    'can_edit_cover': manage && status != 'cancelled',
    'can_remove_cover': manage,
  };
}

Map<String, Object?> eventJson({
  String id = 'e1',
  String name = 'کوه توچال',
  String status = 'scheduled',
  String start = '2026-12-01',
  String? end,
  String? time,
  String? location,
  double? latitude,
  double? longitude,
  String organizer = 'p1',
  List<Map<String, Object?>>? attendees,
  List<Map<String, Object?>> guests = const [],
  bool manage = true,
  String? cover,
  List<String> recentFiles = const [],
}) {
  final going =
      attendees ?? threeAttendees(frozen: status == 'finalized');
  return {
    ...eventSummaryJson(
      id: id,
      name: name,
      status: status,
      start: start,
      end: end,
      time: time,
      location: location,
      organizer: organizer,
      attendees: going.length,
      guests: guests.length,
      cover: cover,
      recentFiles: recentFiles,
    ),
    'latitude': latitude,
    'longitude': longitude,
    'attendees': going,
    'guests': guests,
    'capabilities': capabilitiesJson(status, manage: manage),
    'created_at': '2026-11-20T08:00:00Z',
    'updated_at': '2026-11-20T08:00:00Z',
    'published_at': status == 'draft' ? null : '2026-11-21T08:00:00Z',
    'cancelled_at': status == 'cancelled' ? '2026-11-22T08:00:00Z' : null,
    'finalized_at': status == 'finalized' ? '2026-11-22T08:00:00Z' : null,
  };
}
