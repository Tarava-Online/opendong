import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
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
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final current = room.player(view.playerId);
    final mine = room.controls(view.playerId);
    final name = current?.name ?? '';
    return GamePage(
      children: [
        Text(
          l10n.gamesTdTurn(name),
          key: const Key('td-turn'),
          textAlign: TextAlign.center,
          style: AppTypography.headlineMd,
        ),
        Text(
          l10n.gamesTdCardsLeft(view.cardsLeft),
          textAlign: TextAlign.center,
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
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
            BigButton(
              key: const Key('td-truth'),
              label: l10n.gamesTdTruth,
              onPressed: () => sendAction(
                context,
                controller,
                player,
                'choose',
                data: {'kind': 'truth'},
              ),
            ),
            BigButton(
              key: const Key('td-dare'),
              label: l10n.gamesTdDare,
              kind: BigButtonKind.tonal,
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
          if (mine && player != null) ...[
            BigButton(
              key: const Key('td-done'),
              label: l10n.gamesTdDone,
              onPressed: () => sendAction(context, controller, player, 'done'),
            ),
            BigButton(
              key: const Key('td-pass'),
              label: view.passesLeft > 0
                  ? l10n.gamesTdPass(view.passesLeft)
                  : l10n.gamesTdPassCost,
              kind: BigButtonKind.outlined,
              onPressed: () => sendAction(context, controller, player, 'pass'),
            ),
          ],
        ];
      case TruthDareView.voting:
        return [
          _card(context, view),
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
    final card = view.card;
    if (card == null) return const SizedBox.shrink();
    final truth = card.kind == 'truth';
    final other = room.player(card.otherId)?.name ?? '';
    return BigPanel(
      color: truth ? scheme.primaryContainer : scheme.tertiaryContainer,
      child: Column(
        children: [
          Text(
            truth ? l10n.gamesTdTruth : l10n.gamesTdDare,
            style: AppTypography.labelLg.copyWith(
              color: truth
                  ? scheme.onPrimaryContainer
                  : scheme.onTertiaryContainer,
            ),
          ),
          const SizedBox(height: 8),
          Text(
            card.textWith(other.isEmpty ? l10n.gamesTdSomeone : other),
            key: const Key('td-card'),
            textAlign: TextAlign.center,
            style: AppTypography.headlineMd.copyWith(
              color: truth
                  ? scheme.onPrimaryContainer
                  : scheme.onTertiaryContainer,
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
      TextButton(
        key: const Key('td-next'),
        style: TextButton.styleFrom(minimumSize: const Size.fromHeight(48)),
        onPressed: () => sendAction(context, controller, me.id, 'next'),
        child: Text(l10n.gamesTdNext),
      ),
    ];
  }
}
