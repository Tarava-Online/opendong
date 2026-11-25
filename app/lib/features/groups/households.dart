import '../../api/group_models.dart';

/// A bearer and the people whose share they pay.
class Household {
  Household(this.bearer);

  final Person bearer;
  final List<Person> others = [];

  List<Person> get everyone => [bearer, ...others];
}

/// Groups [people] by `bearer_person_id`, keeping the server's order. A person
/// whose bearer is not a self-bearing person of the list (which the server
/// does not allow) is shown on their own rather than dropped.
List<Household> groupHouseholds(List<Person> people) {
  final households = <String, Household>{
    for (final person in people)
      if (person.bearsOwnShare) person.id: Household(person),
  };
  for (final person in people) {
    if (person.bearsOwnShare) continue;
    final household = households[person.bearerPersonId];
    if (household != null) {
      household.others.add(person);
    }
  }
  return [
    for (final person in people)
      if (households[person.id] case final household?)
        household
      else if (!households.containsKey(person.bearerPersonId))
        Household(person),
  ];
}
