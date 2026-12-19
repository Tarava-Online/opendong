import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../profile/profile_widgets.dart';
import 'game_widgets.dart';
import 'games_text.dart';
import 'join_flow.dart';

/// The games where a player can come in while the game runs.
bool gameAllowsLateJoin(String game) =>
    game == GameIds.truthDare || game == GameIds.chance;

/// Whether [room] shows the join bar: a game that runs and in which this
/// phone has no player. [accepted] is a join of a game without late join that
/// the server accepted (the player plays from the next round).
bool showJoinBar(Room room, {required bool accepted}) =>
    room.status == RoomStatus.playing &&
    room.view?.phase != 'finished' &&
    (room.mine.isEmpty || accepted);

/// A bar on top of a running game for a phone that is not playing: one big
/// button to join with the people of this phone. In a game without late join
/// the server may refuse; its text is shown then, and when it accepts the bar
/// says that the player starts with the next round.
class JoinBar extends ConsumerStatefulWidget {
  const JoinBar({
    required this.room,
    required this.controller,
    required this.groupId,
    required this.accepted,
    required this.onAccepted,
    super.key,
  });

  final Room room;
  final RoomController controller;
  final String groupId;

  /// The server accepted the join of a game without late join.
  final bool accepted;
  final VoidCallback onAccepted;

  @override
  ConsumerState<JoinBar> createState() => _JoinBarState();
}

class _JoinBarState extends ConsumerState<JoinBar> {
  bool _busy = false;

  Future<void> _join() async {
    final l10n = AppLocalizations.of(context);
    final room = widget.room;
    setState(() => _busy = true);
    final outcome = await joinWithAgeCheck(
      context,
      ref,
      groupId: widget.groupId,
      adultRoom: isAdultRoom(room.level),
      join: widget.controller.join,
    );
    if (!mounted) return;
    setState(() => _busy = false);
    if (outcome.cancelled) return;
    final error = outcome.error;
    if (error != null) {
      showMessage(context, gamesErrorText(l10n, error));
      return;
    }
    if (!gameAllowsLateJoin(room.game)) widget.onAccepted();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final late = gameAllowsLateJoin(widget.room.game);
    return Container(
      key: const Key('join-bar'),
      width: double.infinity,
      color: scheme.secondaryContainer,
      padding: EdgeInsets.all(tokens.spaceMd),
      child: widget.accepted
          ? Text(
              l10n.uxGamesJoinNextRound,
              key: const Key('join-bar-next'),
              textAlign: TextAlign.center,
              style: AppTypography.titleMd.copyWith(
                color: scheme.onSecondaryContainer,
              ),
            )
          : Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (late)
                  Padding(
                    padding: EdgeInsets.only(bottom: tokens.spaceSm),
                    child: Text(
                      l10n.uxGamesJoinBarHint,
                      textAlign: TextAlign.center,
                      style: AppTypography.bodyMd.copyWith(
                        color: scheme.onSecondaryContainer,
                      ),
                    ),
                  ),
                BigButton(
                  key: const Key('join-bar-button'),
                  label: l10n.uxGamesJoinBarButton,
                  onPressed: _busy ? null : _join,
                ),
              ],
            ),
    );
  }
}
