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
    // A member's own name is changed in the profile, never here.
    return PersonPermissions(
      weight: isAdmin,
      bearer: isAdmin,
      role: isAdmin,
      remove: isAdmin && target.id != myPersonId,
    );
  }
  final manages = isAdmin || target.guardianPersonId == myPersonId;
  return PersonPermissions(
    name: manages,
    weight: manages,
    bearer: manages,
    guardian: isAdmin,
    remove: manages,
  );
}

/// Who may be chosen as [target]'s bearer: active members who bear their own
/// share, plus [target] itself when it is a member. Someone who bears others
/// cannot get another bearer.
List<Person> eligibleBearers(Person target, List<Person> people) {
  final bearsOthers = people.any(
    (p) => p.id != target.id && p.bearerPersonId == target.id,
  );
  bool eligible(Person person) {
    if (person.id == target.id) return target.isMember;
    return !bearsOthers &&
        person.isMember &&
        person.bearsOwnShare &&
        !person.isDeleted;
  }

  return people.where(eligible).toList();
}

/// Members who can guard a dependent or hold the fund.
List<Person> activeMembers(List<Person> people) => [
  for (final person in people)
    if (person.isMember && !person.isDeleted) person,
];
