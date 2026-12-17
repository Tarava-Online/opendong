import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_style.dart';
import 'game_widgets.dart';

/// All phases of truth or dare (contract section 4.2).
class TruthDareScreen extends StatelessWidget {
  const TruthDareScreen({
    required this.room,
    required this.controller,
    super.key,
  });

  final Room room;
  final RoomController controller;

  @override
  Widget build(BuildContext context) {
    final view = room.view;
    if (view is! TruthDareView) {
      return const GamePage(children: [WaitingCard()]);
    }
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final current = room.player(view.playerId);
    final mine = room.controls(view.playerId);
    final name = current?.name ?? '';
    return GameShell(
      room: room,
      controller: controller,
      children: [
        SizedBox(height: tokens.spaceMd),
        ..._phase(context, view, mine, name),
        ..._hostSkip(context, view),
      ],
    );
  }

  List<Widget> _phase(
    BuildContext context,
    TruthDareView view,
    bool mine,
    String name,
  ) {
    final l10n = AppLocalizations.of(context);
    final player = view.playerId;
    switch (view.phase) {
      case TruthDareView.choose:
        if (mine && player != null) {
          return [
            Text(
              l10n.gamesTdChoose,
              textAlign: TextAlign.center,
              style: AppTypography.titleMd,
            ),
            _ActionButton(
              key: const Key('td-truth'),
              label: l10n.gamesTdTruth,
              color: GameColors.emerald,
              onPressed: () => sendAction(
                context,
                controller,
                player,
                'choose',
                data: {'kind': 'truth'},
              ),
            ),
            _ActionButton(
              key: const Key('td-dare'),
              label: l10n.gamesTdDare,
              color: GameColors.orange,
              onPressed: () => sendAction(
                context,
                controller,
                player,
                'choose',
                data: {'kind': 'dare'},
              ),
            ),
          ];
        }
        return [WaitingCard(text: l10n.gamesTdWaitChoose(name))];
      case TruthDareView.cardPhase:
        return [
          _card(context, view),
          if (mine && player != null)
            Row(
              children: [
                Expanded(
                  child: _ActionButton(
                    key: const Key('td-done'),
                    label: l10n.gamesTdDid,
                    color: GameColors.emerald,
                    onPressed: () =>
                        sendAction(context, controller, player, 'done'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _ActionButton(
                    key: const Key('td-pass'),
                    label: view.passesLeft > 0
                        ? l10n.gamesTdSkipped
                        : l10n.gamesTdPassCost,
                    grey: true,
                    onPressed: () =>
                        sendAction(context, controller, player, 'pass'),
                  ),
                ),
              ],
            ),
        ];
      case TruthDareView.voting:
        return [
          _card(context, view),
          Text(
            l10n.gamesTdGroupVote,
            key: const Key('td-group-vote'),
            textAlign: TextAlign.center,
            style: AppTypography.labelLg.copyWith(
              decoration: TextDecoration.underline,
            ),
          ),
          VotePanel(
            question: l10n.gamesTdVoteQuestion,
            room: room,
            vote: view.vote,
            eligible: (p) => p.id != view.playerId,
            onVote: (playerId, agree) => sendAction(
              context,
              controller,
              playerId,
              'vote',
              data: {'agree': agree},
            ),
          ),
        ];
      default:
        return const [WaitingCard()];
    }
  }

  Widget _card(BuildContext context, TruthDareView view) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final card = view.card;
    if (card == null) return const SizedBox.shrink();
    final truth = card.kind == 'truth';
    final other = room.player(card.otherId)?.name ?? '';
    return Container(
      key: const Key('td-card-panel'),
      margin: EdgeInsets.symmetric(vertical: tokens.spaceMd),
      padding: EdgeInsets.all(tokens.spaceLg),
      decoration: BoxDecoration(
        color: scheme.surface,
        borderRadius: BorderRadius.circular(28),
        border: Border.all(color: scheme.outlineVariant),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Align(
            alignment: AlignmentDirectional.centerStart,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              decoration: BoxDecoration(
                color: truth ? GameColors.mint : GameColors.peach,
                borderRadius: BorderRadius.circular(20),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    truth ? Icons.chat_bubble_outline : Icons.bolt,
                    size: 18,
                    color: GameColors.brown,
                  ),
                  const SizedBox(width: 6),
                  Text(
                    truth ? l10n.gamesTdTruth : l10n.gamesTdDare,
                    style: AppTypography.labelLg.copyWith(
                      color: GameColors.brown,
                    ),
                  ),
                ],
              ),
            ),
          ),
          SizedBox(height: tokens.spaceLg),
          Text(
            card.textWith(other.isEmpty ? l10n.gamesTdSomeone : other),
            key: const Key('td-card'),
            textAlign: TextAlign.center,
            style: AppTypography.headlineMd,
          ),
          SizedBox(height: tokens.spaceLg),
          const Divider(),
          Text(
            l10n.gamesTdCardsLeft(view.cardsLeft),
            style: AppTypography.bodySm.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }

  /// The host may move on when the player of the turn is gone or asleep.
  List<Widget> _hostSkip(BuildContext context, TruthDareView view) {
    if (!room.isHost || view.phase == TruthDareView.finished) return const [];
    final l10n = AppLocalizations.of(context);
    final me = firstMine(room, (_) => true);
    if (me == null) return const [];
    return [
      const SizedBox(height: 8),
      OutlinedButton(
        key: const Key('td-next'),
        style: OutlinedButton.styleFrom(
          minimumSize: const Size.fromHeight(48),
          foregroundColor: GameColors.danger,
          side: const BorderSide(color: GameColors.danger),
        ),
        onPressed: () => sendAction(context, controller, me.id, 'next'),
        child: Text(l10n.gamesTdNext),
      ),
    ];
  }
}

/// A big pill button of a game: coloured, or grey.
class _ActionButton extends StatelessWidget {
  const _ActionButton({
    required this.label,
    required this.onPressed,
    this.color,
    this.grey = false,
    super.key,
  });

  final String label;
  final VoidCallback onPressed;
  final Color? color;
  final bool grey;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: FilledButton(
        style: FilledButton.styleFrom(
          minimumSize: const Size.fromHeight(56),
          backgroundColor: grey ? scheme.surfaceContainerHigh : color,
          foregroundColor: grey ? scheme.onSurface : Colors.white,
          shape: const StadiumBorder(),
        ),
        onPressed: onPressed,
        child: Text(label, textAlign: TextAlign.center),
      ),
    );
  }
}
