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
