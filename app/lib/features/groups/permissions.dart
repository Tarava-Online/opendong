/// Who may change what (ADR-0004 and `groupPersonUpdate`). The server decides;
/// this only keeps the app from offering what it would refuse.
library;

import '../../api/group_models.dart';

class PersonPermissions {
  const PersonPermissions({
    this.name = false,
    this.weight = false,
    this.bearer = false,
    this.role = false,
    this.guardian = false,
    this.remove = false,
  });

  final bool name;
  final bool weight;
  final bool bearer;
  final bool role;
  final bool guardian;

  /// `DELETE`; removing yourself is "leave the group" instead.
  final bool remove;

  bool get canEdit => name || weight || bearer || role || guardian;
}

PersonPermissions permissionsFor(
  Person target, {
  required String myPersonId,
  required bool isAdmin,
}) {
  if (target.isMember) {
    final isMe = target.id == myPersonId;
    // A member's own name is changed in the profile, never here. Only they
    // choose who pays their share; an admin may only hand it back to them.
    return PersonPermissions(
      weight: isAdmin,
      bearer: isMe || (isAdmin && !target.bearsOwnShare),
      role: isAdmin,
      remove: isAdmin && !isMe,
    );
  }
  final manages = isAdmin || target.guardianPersonId == myPersonId;
  return PersonPermissions(
    name: manages,
    weight: manages,
    bearer: manages,
    guardian: manages,
    remove: manages,
  );
}

/// Whether [target] pays for another member, which keeps them from getting
/// another bearer. Dependents they pay for move along to the new one.
bool bearsMembers(Person target, List<Person> people) => people.any(
  (p) => p.isMember && p.id != target.id && p.bearerPersonId == target.id,
);

/// Who the caller may choose as [target]'s guardian: active members, but an
/// admin cannot make themself one unless they already are.
List<Person> eligibleGuardians(
  Person target,
  List<Person> people, {
  required String myPersonId,
  required bool isAdmin,
}) => [
  for (final person in activeMembers(people))
    if (!isAdmin ||
        person.id != myPersonId ||
        target.guardianPersonId == myPersonId)
      person,
];

/// Who the caller may choose as [target]'s bearer. A bearer is an active
/// member who bears their own share, and someone who bears other members
/// cannot get another bearer. On top of that:
///
/// * a member picks any bearer for themself, or themself;
/// * an admin may only hand another member's share back to that member;
/// * a dependent is borne by its guardian or by the guardian's bearer, for an
///   admin or that guardian. [guardianPersonId] is a guardian about to be set.
List<Person> eligibleBearers(
  Person target,
  List<Person> people, {
  required String myPersonId,
  required bool isAdmin,
  String? guardianPersonId,
}) {
  final locked = bearsMembers(target, people);
  bool canBear(Person person) =>
      !locked &&
      person.isMember &&
      person.bearsOwnShare &&
      !person.isDeleted;

  if (target.isMember) {
    final isMe = target.id == myPersonId;
    if (!isMe && !isAdmin) return const [];
    return [
      for (final person in people)
        if (person.id == target.id || (isMe && canBear(person))) person,
    ];
  }

  if (!isAdmin && target.guardianPersonId != myPersonId) return const [];
  final guardianId = guardianPersonId ?? target.guardianPersonId;
  final allowed = {
    for (final person in people)
      if (person.id == guardianId) ...[person.id, person.bearerPersonId],
  };
  return [
    for (final person in people)
      if (allowed.contains(person.id) && canBear(person)) person,
  ];
}

/// Members who can guard a dependent or hold the fund.
List<Person> activeMembers(List<Person> people) => [
  for (final person in people)
    if (person.isMember && !person.isDeleted) person,
];
