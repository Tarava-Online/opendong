import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// The end of a game: the scores, "again" for the host.
class EndView extends StatelessWidget {
  const EndView({
    required this.room,
    required this.controller,
    required this.onBack,
    super.key,
  });

  final Room room;
  final RoomController controller;
  final VoidCallback onBack;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final view = room.view;
    final players = [...room.players]
      ..sort((a, b) => b.score.compareTo(a.score));
    String? headline;
    if (view is PantomimeView) {
      final a = view.teamScores[0];
      final b = view.teamScores[1];
      headline = a == b
          ? l10n.gamesEndDraw
          : l10n.gamesEndTeamWin(a > b ? 1 : 2);
    }
    final host = room.isHost;
    return GamePage(
      children: [
        Text(
          l10n.gamesEndTitle,
          textAlign: TextAlign.center,
          style: AppTypography.headlineLg,
        ),
        SizedBox(height: tokens.spaceMd),
        if (view is PantomimeView) ...[
          TeamScores(scores: view.teamScores),
          SizedBox(height: tokens.spaceMd),
          Text(
            headline!,
            key: const Key('end-headline'),
            textAlign: TextAlign.center,
            style: AppTypography.headlineMd,
          ),
          SizedBox(height: tokens.spaceMd),
        ],
        Text(l10n.gamesScores, style: AppTypography.titleMd),
        for (final p in players)
          ListTile(
            key: Key('end-score-${p.id}'),
            contentPadding: EdgeInsets.zero,
            title: Text(p.name),
            trailing: Text(
              l10n.gamesPoints(p.score),
              style: AppTypography.labelLg,
            ),
          ),
        SizedBox(height: tokens.spaceLg),
        if (host)
          BigButton(
            key: const Key('end-again'),
            label: l10n.gamesAgain,
            onPressed: controller.state.busy > 0
                ? null
                : () async {
                    final error = await controller.again();
                    if (error != null && context.mounted) {
                      ScaffoldMessenger.of(context).showSnackBar(
                        SnackBar(content: Text(gamesErrorText(l10n, error))),
                      );
                    }
                  },
          )
        else
          Text(
            l10n.gamesWaitAgain,
            key: const Key('end-wait'),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
        BigButton(
          key: const Key('end-back'),
          label: l10n.gamesBackToGames,
          kind: BigButtonKind.outlined,
          onPressed: onBack,
        ),
      ],
    );
  }
}
