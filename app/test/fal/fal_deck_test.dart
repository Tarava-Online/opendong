import 'dart:math';

import 'package:dongino/features/fal/fal_deck.dart';
import 'package:flutter_test/flutter_test.dart';

List<String> _ids(int n) => [for (var i = 1; i <= n; i++) 'p$i'];

/// Draws [count] times, feeding each round back in.
List<String> _drawMany(List<String> ids, int count, Random random) {
  var shown = <String>[];
  final drawn = <String>[];
  for (var i = 0; i < count; i++) {
    final pick = pickFal(ids: ids, shown: shown, random: random);
    shown = pick.shown;
    drawn.add(pick.id);
  }
  return drawn;
}

void main() {
  test('every poem comes once before any comes again', () {
    for (var seed = 0; seed < 20; seed++) {
      final ids = _ids(12);
      final drawn = _drawMany(ids, 12, Random(seed));
      expect(drawn.toSet(), ids.toSet(), reason: 'seed $seed');
      expect(drawn, hasLength(12));
    }
  });

  test('each full round holds every poem exactly once', () {
    final ids = _ids(7);
    final drawn = _drawMany(ids, 7 * 5, Random(3));
    for (var round = 0; round < 5; round++) {
      final part = drawn.sublist(round * 7, round * 7 + 7);
      expect(part.toSet(), ids.toSet(), reason: 'round $round');
    }
  });

  test('a new round never starts with the poem that ended the last', () {
    final ids = _ids(3);
    for (var seed = 0; seed < 50; seed++) {
      final drawn = _drawMany(ids, 30, Random(seed));
      for (var i = 3; i < drawn.length; i += 3) {
        expect(drawn[i], isNot(drawn[i - 1]), reason: 'seed $seed at $i');
      }
    }
  });

  test('a finished round starts a new list of one', () {
    final ids = _ids(3);
    final pick = pickFal(ids: ids, shown: ['p1', 'p2', 'p3'], random: Random(1));
    expect(pick.shown, [pick.id]);
    expect(pick.id, isNot('p3'));
  });

  test('the pick is added last to what was shown', () {
    final pick = pickFal(ids: _ids(5), shown: ['p2', 'p4'], random: Random(1));
    expect(pick.shown, ['p2', 'p4', pick.id]);
    expect(['p1', 'p3', 'p5'], contains(pick.id));
  });

  test('ids that are no longer in the book are forgotten', () {
    final pick = pickFal(
      ids: _ids(3),
      shown: ['gone', 'p1', 'also-gone'],
      random: Random(1),
    );
    expect(pick.shown, ['p1', pick.id]);
    expect(pick.id, isNot('p1'));
  });

  test('the same seed gives the same draw', () {
    final a = _drawMany(_ids(30), 10, Random(42));
    final b = _drawMany(_ids(30), 10, Random(42));
    expect(a, b);
  });

  test('one poem can only repeat itself', () {
    final drawn = _drawMany(['only'], 3, Random(1));
    expect(drawn, ['only', 'only', 'only']);
  });

  test('without poems it is an error', () {
    expect(
      () => pickFal(ids: const [], shown: const [], random: Random(1)),
      throwsArgumentError,
    );
  });
}
