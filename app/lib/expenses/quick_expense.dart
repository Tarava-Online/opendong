/// The choices the quick expense form makes for the user. The server stays the
/// authority: it refuses an event that takes no expenses any longer.
library;

import '../api/event_models.dart';
import '../api/expense_models.dart';
import '../api/group_models.dart';

/// The phases of an event whose status is `scheduled`: only these take
/// expenses (ADR-0006).
const quickExpensePhases = [
  EventPhase.active,
  EventPhase.upcoming,
  EventPhase.past,
];

/// Where the last expense went: ids only, never a name or an amount.
typedef ExpensePlace = ({String groupId, String eventId});

/// An event the expense can go to.
class QuickTarget {
  const QuickTarget(this.group, this.event);

  final Group group;
  final EventSummary event;

  ExpensePlace get place => (groupId: group.id, eventId: event.id);
}

/// The event chosen without asking: the [last] one used while it is still
/// open, else the only one in progress that the user attends, else the only
/// one there is. Null when it is not clear, so that money never goes to a
/// guess.
QuickTarget? chooseQuickTarget(List<QuickTarget> targets, ExpensePlace? last) {
  for (final target in targets) {
    if (target.place == last) return target;
  }
  final active = [
    for (final target in targets)
      if (target.event.phase == EventPhase.active && target.event.iAmAttending)
        target,
  ];
  if (active.length == 1) return active.single;
  return targets.length == 1 ? targets.single : null;
}

/// The category named by the widget; null for «+» and for anything unknown.
ExpenseCategory? quickCategory(String? name) =>
    ExpenseCategory.values.where((c) => c.name == name).firstOrNull;
