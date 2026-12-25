import 'package:dongino/api/event_models.dart';
import 'package:dongino/api/expense_models.dart';
import 'package:dongino/api/group_models.dart';
import 'package:dongino/expenses/quick_expense.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';

QuickTarget _target(
  String id, {
  String phase = 'upcoming',
  String group = 'g1',
  bool attending = true,
}) => QuickTarget(
  Group.fromJson(groupJson(id: group)),
  EventSummary.fromJson({
    ...eventSummaryJson(id: id, phase: phase),
    'i_am_attending': attending,
  }),
);

void main() {
  test('the event used last wins while it is open', () {
    final past = _target('old', phase: 'past');
    final targets = [_target('now', phase: 'active'), past];
    expect(
      chooseQuickTarget(targets, (groupId: 'g1', eventId: 'old')),
      same(past),
    );
  });

  test('a closed last event gives way to the one in progress', () {
    final active = _target('now', phase: 'active');
    expect(
      chooseQuickTarget(
        [_target('later'), active],
        (groupId: 'g1', eventId: 'closed'),
      ),
      same(active),
    );
  });

  test('the same event id in another group is not the last one', () {
    final targets = [_target('e1', group: 'g2'), _target('e2', group: 'g2')];
    expect(chooseQuickTarget(targets, (groupId: 'g1', eventId: 'e1')), isNull);
  });

  test('an unclear choice is left to the user', () {
    expect(chooseQuickTarget([], null), isNull);
    expect(chooseQuickTarget([_target('a'), _target('b')], null), isNull);
    expect(
      chooseQuickTarget([
        _target('a', phase: 'active'),
        _target('b', phase: 'active'),
      ], null),
      isNull,
    );
    // In progress, but without the user.
    expect(
      chooseQuickTarget([
        _target('a', phase: 'active', attending: false),
        _target('b'),
      ], null),
      isNull,
    );
  });

  test('the only open event needs no question', () {
    final only = _target('a', phase: 'past');
    expect(chooseQuickTarget([only], null), same(only));
  });

  test('a category comes from the known list only', () {
    expect(quickCategory('fuel'), ExpenseCategory.fuel);
    expect(quickCategory(''), isNull);
    expect(quickCategory('/v1/me'), isNull);
    expect(quickCategory(null), isNull);
  });
}
