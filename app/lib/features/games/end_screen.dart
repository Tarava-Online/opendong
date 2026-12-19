import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../fal/fal_share.dart';
import '../groups/group_services.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'game_widgets.dart';
import 'games_text.dart';
import 'results_charts.dart';
import 'results_share.dart';

/// The end of a game: the podium chart, the stacked bars of the parts of the
/// results, the awards, and the pills "share as picture", "one more round"
/// (host) and the link "back".
class EndView extends ConsumerStatefulWidget {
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
  ConsumerState<EndView> createState() => _EndViewState();
}

class _EndViewState extends ConsumerState<EndView> {
  /// The players whose lines are open.
  final Set<String> _open = {};
  bool _sharing = false;

  Room get _room => widget.room;

  void _toggle(ResultRow row) {
    setState(() {
      if (!_open.add(row.id)) _open.remove(row.id);
    });
  }

  String _summary(AppLocalizations l10n, List<ResultRow> rows) {
    final view = _room.view;
    final rounds = view?.progress?.rounds ?? switch (view) {
      PantomimeView(:final rounds) => rounds,
      EsmFamilView(:final rounds) => rounds,
      _ => null,
    };
    return [
      if (rounds != null && rounds > 0) l10n.gamesResRounds(rounds),
      l10n.gamesResPlayers(rows.length),
    ].join(' · ');
  }

  List<({String key, String text})> _awards(AppLocalizations l10n) => [
    for (final a in _room.view?.awards ?? const <GameAward>[])
      if (awardLabel(l10n, a.key, _room.player(a.playerId)?.name ?? '')
          case final text?)
        (key: a.key, text: text),
  ];

  /// The results as a picture; when the picture cannot be made or handed
  /// over, the text is shared instead.
  Future<void> _share() async {
    final l10n = AppLocalizations.of(context);
    final rows = resultRows(_room);
    final title = l10n.gamesResTitle(roomTitle(l10n, _room));
    final summary = _summary(l10n, rows);
    final awards = _awards(l10n);
    final text = resultsShareText(
      l10n: l10n,
      title: title,
      summary: summary,
      rows: rows,
      awards: awards,
    );
    setState(() => _sharing = true);
    try {
      final card = ResultsShareCard(
        title: title,
        summary: summary,
        rows: rows,
        awards: awards,
        footer: l10n.falShareFooter,
      );
      final png = await ref.read(falCaptureProvider)(context, card);
      await ref.read(shareResultsImageProvider)(png, text);
    } on Object {
      try {
        await ref.read(shareTextProvider)(text);
      } on Exception {
        // The share sheet is the platform's; nothing to show here.
      }
    } finally {
      if (mounted) setState(() => _sharing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final tone = GamePalette.at(context, GamePalette.results);
    final room = _room;
    final view = room.view;
    final rows = resultRows(room);
    String? headline;
    if (view is PantomimeView) {
      final a = view.teamScores[0];
      final b = view.teamScores[1];
      headline = a == b
          ? l10n.gamesEndDraw
          : l10n.gamesEndTeamWin(a > b ? 1 : 2);
    }
    final summary = _summary(l10n, rows);
    final awards = _awards(l10n);
    final withResults = [
      for (final r in rows)
        if (r.result != null && chartKeys(l10n, [r]).isNotEmpty) r,
    ];
    return GamePage(
      children: [
        Text(
          l10n.gamesResTitle(roomTitle(l10n, room)),
          key: const Key('end-title'),
          textAlign: TextAlign.center,
          style: AppTypography.headlineLg,
        ),
        Text(
          summary,
          key: const Key('end-summary'),
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceMd),
        if (view is PantomimeView) ...[
          TeamChips(scores: view.teamScores, tone: tone),
          SizedBox(height: tokens.spaceMd),
          Text(
            headline!,
            key: const Key('end-headline'),
            textAlign: TextAlign.center,
            style: AppTypography.headlineMd,
          ),
          SizedBox(height: tokens.spaceMd),
        ],
        if (rows.isNotEmpty) PodiumChart(rows: rows, tone: tone),
        if (rows.length > 3) RestRows(rows: rows.sublist(3), tone: tone),
        if (withResults.isNotEmpty) ...[
          SizedBox(height: tokens.spaceLg),
          Container(
            key: const Key('end-stacked-bar'),
            padding: EdgeInsets.all(tokens.spaceLg),
            decoration: BoxDecoration(
              color: cardColor(scheme),
              borderRadius: BorderRadius.circular(32),
              boxShadow: softShadow,
            ),
            child: StackedBarsChart(
              rows: withResults,
              tone: tone,
              open: _open,
              onToggle: _toggle,
            ),
          ),
        ],
        if (awards.isNotEmpty) ...[
          SizedBox(height: tokens.spaceLg),
          AwardCards(awards: awards, tone: tone),
        ],
        SizedBox(height: tokens.spaceXl),
        PillButton(
          buttonKey: const Key('end-share'),
          tone: tone,
          icon: Icons.ios_share,
          label: l10n.gamesResShare,
          onPressed: _sharing ? null : _share,
        ),
        SizedBox(height: tokens.spaceSm),
        if (room.isHost)
          PillButton(
            buttonKey: const Key('end-again'),
            tone: tone,
            kind: PillKind.tonal,
            label: l10n.gamesAgain,
            onPressed: widget.controller.state.busy > 0
                ? null
                : () async {
                    final error = await widget.controller.again();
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
        SizedBox(height: tokens.spaceSm),
        Center(
          child: TextButton(
            key: const Key('end-back'),
            style: TextButton.styleFrom(foregroundColor: tone.ink),
            onPressed: widget.onBack,
            child: Text(l10n.gamesBackToGames),
          ),
        ),
      ],
    );
  }
}
