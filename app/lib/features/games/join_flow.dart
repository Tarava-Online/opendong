import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../games/game_models.dart';
import '../../games/games_api.dart';
import '../../games/games_providers.dart';
import 'adult_confirm_sheet.dart';

/// How a join ended.
class JoinOutcome {
  const JoinOutcome({this.error, this.cancelled = false});

  /// The server's refusal; null when it joined or was cancelled.
  final GamesException? error;

  /// The age sheet was dismissed, or the screen went away.
  final bool cancelled;

  bool get joined => error == null && !cancelled;
}

/// The person ids this phone joins with: the member and the dependents it is
/// the guardian of; an adult room takes the member alone. Null when the people
/// cannot be loaded: the server then joins the caller alone.
Future<List<String>?> joinPersonIds(
  WidgetRef ref,
  String groupId, {
  required bool adultRoom,
}) async {
  try {
    final people = await ref.read(myGamePeopleProvider(groupId).future);
    final ids = [
      for (final p in people)
        if (!adultRoom || p.isMe) p.id,
    ];
    return ids.isEmpty ? null : ids;
  } on Object {
    return null;
  }
}

/// Joins a room with the people of this phone. When the account has not
/// confirmed its age the sheet comes once and the join is made once more.
Future<JoinOutcome> joinWithAgeCheck(
  BuildContext context,
  WidgetRef ref, {
  required String groupId,
  required bool adultRoom,
  required Future<GamesException?> Function(List<String>? personIds) join,
}) async {
  final ids = await joinPersonIds(ref, groupId, adultRoom: adultRoom);
  if (!context.mounted) return const JoinOutcome(cancelled: true);
  var error = await join(ids);
  if (error?.code == GamesErrors.adultConfirmationRequired &&
      context.mounted) {
    if (!await confirmAdultAge(context) || !context.mounted) {
      return const JoinOutcome(cancelled: true);
    }
    error = await join(ids);
  }
  return JoinOutcome(error: error);
}

/// Whether [room] is an adult room (only members with their own account).
bool isAdultRoom(String level) => level == Levels.adult;
