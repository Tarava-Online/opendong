/// Wire models of the `groups` tag of `contract/openapi.yaml`.
///
/// They hold names and phone numbers: no `toString` on purpose, and nothing of
/// them is ever written to disk.
library;

/// `GroupRole`.
enum GroupRole {
  admin,
  member;

  static GroupRole fromWire(Object? value) => switch (value) {
    'admin' => admin,
    'member' => member,
    _ => throw const FormatException('unknown role'),
  };
}

/// `Person.kind`.
enum PersonKind {
  member,
  dependent;

  static PersonKind fromWire(Object? value) => switch (value) {
    'member' => member,
    'dependent' => dependent,
    _ => throw const FormatException('unknown kind'),
  };
}

/// `Invite.kind`.
enum InviteKind {
  code,
  phone;

  static InviteKind fromWire(Object? value) => switch (value) {
    'code' => code,
    'phone' => phone,
    _ => throw const FormatException('unknown invite kind'),
  };
}

DateTime _date(Object? value) => DateTime.parse(value! as String);

/// `BearerRequestKind` (ADR-0017).
enum BearerRequestKind {
  bearer,
  guardian;

  /// Null for a kind this version does not know: the row is dropped.
  static BearerRequestKind? fromWire(Object? value) => switch (value) {
    'bearer' => bearer,
    'guardian' => guardian,
    _ => null,
  };
}

/// `PersonBearerRequest`: the pending request the caller made for a person.
class PersonBearerRequest {
  const PersonBearerRequest({
    required this.id,
    required this.kind,
    required this.toPersonId,
    required this.expiresAt,
  });

  /// Null when absent, or of an unknown kind.
  static PersonBearerRequest? fromJson(Object? value) {
    if (value == null) return null;
    final json = Map<String, Object?>.from(value as Map);
    final kind = BearerRequestKind.fromWire(json['kind']);
    if (kind == null) return null;
    return PersonBearerRequest(
      id: json['id']! as String,
      kind: kind,
      toPersonId: json['to_person_id']! as String,
      expiresAt: _date(json['expires_at']),
    );
  }

  final String id;
  final BearerRequestKind kind;

  /// The member who is asked.
  final String toPersonId;
  final DateTime expiresAt;
}

/// `BearerRequest`: a pending request the caller made or has to answer.
class BearerRequest {
  const BearerRequest({
    required this.id,
    required this.kind,
    required this.personId,
    required this.toPersonId,
    required this.requestedByPersonId,
    required this.dependentIds,
    required this.createdAt,
    required this.expiresAt,
  });

  /// Null for a kind this version does not know.
  static BearerRequest? fromJson(Map<String, Object?> json) {
    final kind = BearerRequestKind.fromWire(json['kind']);
    if (kind == null) return null;
    return BearerRequest(
      id: json['id']! as String,
      kind: kind,
      personId: json['person_id']! as String,
      toPersonId: json['to_person_id']! as String,
      requestedByPersonId: json['requested_by_person_id']! as String,
      dependentIds: [
        for (final id in json['dependent_ids']! as List) id as String,
      ],
      createdAt: _date(json['created_at']),
      expiresAt: _date(json['expires_at']),
    );
  }

  final String id;
  final BearerRequestKind kind;

  /// Who the request is about: the member who wants another payer, or the
  /// dependent to hand over.
  final String personId;
  final String toPersonId;
  final String requestedByPersonId;

  /// Incoming only: the dependents that come along on accept.
  final List<String> dependentIds;
  final DateTime createdAt;
  final DateTime expiresAt;
}

/// `BearerRequests`.
class BearerRequests {
  const BearerRequests({this.incoming = const [], this.outgoing = const []});

  factory BearerRequests.fromJson(Map<String, Object?> json) => BearerRequests(
    incoming: _rows(json['incoming']),
    outgoing: _rows(json['outgoing']),
  );

  static List<BearerRequest> _rows(Object? value) => [
    for (final row in value! as List)
      ?BearerRequest.fromJson(Map<String, Object?>.from(row as Map)),
  ];

  final List<BearerRequest> incoming;
  final List<BearerRequest> outgoing;
}

/// `Group`, as seen by the signed-in user.
class Group {
  const Group({
    required this.id,
    required this.name,
    required this.currency,
    required this.custodianPersonId,
    required this.createdAt,
    required this.myPersonId,
    required this.myRole,
    required this.memberCount,
    required this.peopleCount,
  });

  factory Group.fromJson(Map<String, Object?> json) => Group(
    id: json['id']! as String,
    name: json['name']! as String,
    currency: json['currency']! as String,
    custodianPersonId: json['custodian_person_id'] as String?,
    createdAt: _date(json['created_at']),
    myPersonId: json['my_person_id']! as String,
    myRole: GroupRole.fromWire(json['my_role']),
    memberCount: json['member_count']! as int,
    peopleCount: json['people_count']! as int,
  );

  final String id;
  final String name;

  /// `IRT` (toman) in v1.
  final String currency;

  /// The member who holds the fund, or null.
  final String? custodianPersonId;
  final DateTime createdAt;
  final String myPersonId;
  final GroupRole myRole;

  /// Active members (with accounts).
  final int memberCount;

  /// Active members plus dependents.
  final int peopleCount;

  bool get isAdmin => myRole == GroupRole.admin;
}

/// `Person`: a member or a dependent.
class Person {
  const Person({
    required this.id,
    required this.kind,
    required this.displayName,
    required this.avatarUrl,
    required this.role,
    required this.weightPermille,
    required this.bearerPersonId,
    required this.guardianPersonId,
    required this.isMe,
    required this.joinedAt,
    this.bearerRequest,
  });

  factory Person.fromJson(Map<String, Object?> json) => Person(
    id: json['id']! as String,
    kind: PersonKind.fromWire(json['kind']),
    displayName: json['display_name'] as String?,
    avatarUrl: json['avatar_url'] as String?,
    role: json['role'] == null ? null : GroupRole.fromWire(json['role']),
    weightPermille: json['weight_permille']! as int,
    bearerPersonId: json['bearer_person_id']! as String,
    guardianPersonId: json['guardian_person_id'] as String?,
    isMe: json['is_me']! as bool,
    joinedAt: _date(json['joined_at']),
    bearerRequest: PersonBearerRequest.fromJson(json['bearer_request']),
  );

  final String id;
  final PersonKind kind;

  /// Null only for a member whose account was deleted.
  final String? displayName;

  /// Members only; presigned, short-lived.
  final String? avatarUrl;

  /// Null for dependents.
  final GroupRole? role;
  final int weightPermille;

  /// Who pays this person's share; [id] when they bear it themself.
  final String bearerPersonId;

  /// Dependents only.
  final String? guardianPersonId;
  final bool isMe;
  final DateTime joinedAt;

  /// Set only for whoever asked for another bearer or guardian of this person.
  final PersonBearerRequest? bearerRequest;

  bool get isMember => kind == PersonKind.member;
  bool get bearsOwnShare => bearerPersonId == id;
  bool get isDeleted => displayName == null;
}

/// `Invite` (admins only).
class Invite {
  const Invite({
    required this.id,
    required this.kind,
    required this.phone,
    required this.maxUses,
    required this.uses,
    required this.expiresAt,
    required this.createdAt,
  });

  factory Invite.fromJson(Map<String, Object?> json) => Invite(
    id: json['id']! as String,
    kind: InviteKind.fromWire(json['kind']),
    phone: json['phone'] as String?,
    maxUses: json['max_uses']! as int,
    uses: json['uses']! as int,
    expiresAt: _date(json['expires_at']),
    createdAt: _date(json['created_at']),
  );

  final String id;
  final InviteKind kind;

  /// E.164, phone invites only.
  final String? phone;
  final int maxUses;
  final int uses;
  final DateTime expiresAt;
  final DateTime createdAt;
}

/// `InviteCreated`: the only answer that carries the code. Keep it in memory.
class InviteCreated {
  const InviteCreated({required this.invite, required this.code});

  factory InviteCreated.fromJson(Map<String, Object?> json) => InviteCreated(
    invite: Invite.fromJson(json),
    code: json['code']! as String,
  );

  final Invite invite;
  final String code;
}

/// `InvitePreview`.
class InvitePreview {
  const InvitePreview({
    required this.groupName,
    required this.memberCount,
    required this.expiresAt,
    required this.alreadyMember,
  });

  factory InvitePreview.fromJson(Map<String, Object?> json) => InvitePreview(
    groupName: json['group_name']! as String,
    memberCount: json['member_count']! as int,
    expiresAt: _date(json['expires_at']),
    alreadyMember: json['already_member']! as bool,
  );

  final String groupName;
  final int memberCount;
  final DateTime expiresAt;
  final bool alreadyMember;
}

/// `PhoneInviteForMe`: a pending invite to the user's own number.
class PhoneInviteForMe {
  const PhoneInviteForMe({
    required this.id,
    required this.groupName,
    required this.invitedBy,
    required this.expiresAt,
  });

  factory PhoneInviteForMe.fromJson(Map<String, Object?> json) =>
      PhoneInviteForMe(
        id: json['id']! as String,
        groupName: json['group_name']! as String,
        invitedBy: json['invited_by'] as String?,
        expiresAt: _date(json['expires_at']),
      );

  final String id;
  final String groupName;
  final String? invitedBy;
  final DateTime expiresAt;
}
