/// Which poem comes next: no poem repeats until all of them were shown.
library;

import 'dart:math';

class FalPick {
  const FalPick(this.id, this.shown);

  /// The chosen poem.
  final String id;

  /// Every poem shown in this round, in order, [id] last.
  final List<String> shown;
}

/// Picks a poem of [ids] that is not in [shown]. When all were shown, a new
/// round starts, and its first poem is never the one shown last.
///
/// Ids in [shown] that are not in [ids] (a poem that was removed) are dropped.
FalPick pickFal({
  required List<String> ids,
  required List<String> shown,
  required Random random,
}) {
  if (ids.isEmpty) throw ArgumentError.value(ids, 'ids', 'no poems');
  final known = ids.toSet();
  final seen = <String>[
    for (final id in shown)
      if (known.contains(id)) id,
  ];
  final seenSet = seen.toSet();
  var pool = [
    for (final id in ids)
      if (!seenSet.contains(id)) id,
  ];
  var round = seen;
  if (pool.isEmpty) {
    final last = seen.isEmpty ? null : seen.last;
    round = <String>[];
    pool = [
      for (final id in ids)
        if (id != last || ids.length == 1) id,
    ];
  }
  final id = pool[random.nextInt(pool.length)];
  return FalPick(id, [...round, id]);
}
