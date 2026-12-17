import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_style.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// One row of the results, from a server `results` entry or, against an old
/// server, from the score of a player.
class _Row {
  const _Row({
    required this.id,
    required this.name,
    required this.score,
    required this.rank,
    this.result,
  });

  final String id;
  final String name;
  final int score;
  final int rank;
  final PlayerResult? result;
}

/// The end of a game: the podium, a card per player, the awards, and the
/// buttons "again" (host) and "back".
class EndView extends StatefulWidget {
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
  State<EndView> createState() => _EndViewState();
}

class _EndViewState extends State<EndView> {
  /// The cards opened by hand; `null` until the first tap, the first card is
  /// open meanwhile.
  Set<String>? _open;

  Room get _room => widget.room;

  List<_Row> _rows() {
    final results = _room.view?.results;
    if (results != null && results.isNotEmpty) {
      final sorted = [...results]..sort((a, b) => a.rank.compareTo(b.rank));
      return [
        for (final (i, r) in sorted.indexed)
          _Row(
            id: r.playerId,
            name: _room.player(r.playerId)?.name ?? '',
            score: r.score,
            rank: r.rank > 0 ? r.rank : i + 1,
            result: r,
          ),
      ];
    }
    final players = [...(_room.players)]
      ..sort((a, b) => b.score.compareTo(a.score));
    return [
      for (final (i, p) in players.indexed)
        _Row(id: p.id, name: p.name, score: p.score, rank: i + 1),
    ];
  }

  bool _isOpen(_Row row, int index) =>
      _open == null ? index == 0 : _open!.contains(row.id);

  void _toggle(_Row row) {
    setState(() {
      final open = {..._open ?? {_rows().first.id}};
      if (!open.add(row.id)) open.remove(row.id);
      _open = open;
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final room = _room;
    final view = room.view;
    final rows = _rows();
    String? headline;
    if (view is PantomimeView) {
      final a = view.teamScores[0];
      final b = view.teamScores[1];
      headline = a == b
          ? l10n.gamesEndDraw
          : l10n.gamesEndTeamWin(a > b ? 1 : 2);
    }
    final rounds = view?.progress?.rounds ?? switch (view) {
      PantomimeView(:final rounds) => rounds,
      EsmFamilView(:final rounds) => rounds,
      _ => null,
    };
    final summary = [
      if (rounds != null && rounds > 0) l10n.gamesResRounds(rounds),
      l10n.gamesResPlayers(rows.length),
    ].join(' · ');
    final awards = [
      for (final a in view?.awards ?? const <GameAward>[])
        if (awardLabel(l10n, a.key, room.player(a.playerId)?.name ?? '')
            case final text?)
          (key: a.key, text: text),
    ];
    return GameBackdrop(
      tile: GameTiles.of(
        room.game,
        mode: view is ChanceView ? view.mode : room.options['mode'] as String?,
      ),
      child: GamePage(
        children: [
          Text(
            l10n.gamesResTitle(gameName(l10n, room.game)),
            key: const Key('end-title'),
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
          if (rows.isNotEmpty) _Podium(rows: rows),
          Container(
            key: const Key('end-summary'),
            margin: EdgeInsets.symmetric(vertical: tokens.spaceMd),
            padding: const EdgeInsets.symmetric(vertical: 12),
            decoration: BoxDecoration(
              color: scheme.surface,
              borderRadius: BorderRadius.circular(24),
              border: Border.all(color: scheme.outlineVariant),
            ),
            child: Text(
              summary,
              textAlign: TextAlign.center,
              style: AppTypography.bodyMd,
            ),
          ),
          for (final (i, row) in rows.indexed)
            _PlayerCard(
              key: Key('end-score-${row.id}'),
              row: row,
              open: _isOpen(row, i),
              expandable: row.result != null,
              onToggle: () => _toggle(row),
            ),
          if (awards.isNotEmpty) ...[
            SizedBox(height: tokens.spaceMd),
            Wrap(
              key: const Key('end-awards'),
              alignment: WrapAlignment.center,
              spacing: 8,
              runSpacing: 8,
              children: [
                for (final a in awards)
                  Container(
                    key: Key('award-${a.key}'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 14,
                      vertical: 10,
                    ),
                    decoration: BoxDecoration(
                      color: switch (a.key) {
                        'bravest' => GameColors.mint,
                        'most_honest' => GameColors.peach,
                        _ => scheme.surfaceContainerHigh,
                      },
                      borderRadius: BorderRadius.circular(22),
                    ),
                    child: Text(a.text, style: AppTypography.labelLg),
                  ),
              ],
            ),
          ],
          SizedBox(height: tokens.spaceLg),
          Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  key: const Key('end-back'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size.fromHeight(56),
                    shape: const StadiumBorder(),
                  ),
                  onPressed: widget.onBack,
                  child: Text(l10n.gamesBackToGames),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: room.isHost
                    ? FilledButton(
                        key: const Key('end-again'),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size.fromHeight(56),
                          backgroundColor: GameColors.brown,
                          shape: const StadiumBorder(),
                        ),
                        onPressed: widget.controller.state.busy > 0
                            ? null
                            : () async {
                                final error = await widget.controller.again();
                                if (error != null && context.mounted) {
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(
                                      content: Text(
                                        gamesErrorText(l10n, error),
                                      ),
                                    ),
                                  );
                                }
                              },
                        child: Text(l10n.gamesAgain),
                      )
                    : Text(
                        l10n.gamesWaitAgain,
                        key: const Key('end-wait'),
                        textAlign: TextAlign.center,
                        style: AppTypography.bodyMd.copyWith(
                          color: scheme.onSurfaceVariant,
                        ),
                      ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// The first three: the winner in the middle and the tallest block.
class _Podium extends StatelessWidget {
  const _Podium({required this.rows});

  final List<_Row> rows;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    // Second, first, third: the order the podium is drawn in.
    final order = [
      if (rows.length > 1) 1,
      0,
      if (rows.length > 2) 2,
    ];
    Widget place(int i) {
      final row = rows[i];
      final first = i == 0;
      final height = first ? 120.0 : (i == 1 ? 84.0 : 64.0);
      return Expanded(
        child: Column(
          key: Key('podium-${i + 1}'),
          mainAxisAlignment: MainAxisAlignment.end,
          children: [
            PlayerDot(
              name: row.name,
              radius: first ? 38 : 28,
              ring: first ? GameColors.emerald : scheme.outlineVariant,
            ),
            Text(row.name, style: AppTypography.titleMd),
            Text(
              l10n.gamesPoints(row.score),
              style: AppTypography.bodySm.copyWith(
                color: first ? GameColors.emerald : scheme.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 6),
            Container(
              height: height,
              margin: const EdgeInsets.symmetric(horizontal: 4),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: first ? GameColors.mint : scheme.surfaceContainerHigh,
                borderRadius: const BorderRadius.vertical(
                  top: Radius.circular(20),
                ),
              ),
              child: Text(
                digits(i + 1),
                style: AppTypography.headlineLg.copyWith(
                  color: first ? GameColors.emerald : scheme.onSurfaceVariant,
                ),
              ),
            ),
          ],
        ),
      );
    }

    return SizedBox(
      key: const Key('end-podium'),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [for (final i in order) place(i)],
      ),
    );
  }
}

/// A player: the rank, the name and the score; opens to the breakdown.
class _PlayerCard extends StatelessWidget {
  const _PlayerCard({
    required this.row,
    required this.open,
    required this.expandable,
    required this.onToggle,
    super.key,
  });

  final _Row row;
  final bool open;
  final bool expandable;
  final VoidCallback onToggle;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final result = row.result;
    final notDone = result?.stats['not_done'] ?? 0;
    final passes = result?.stats['passes'] ?? 0;
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      decoration: BoxDecoration(
        color: open ? scheme.surface : scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(24),
        border: open ? Border.all(color: scheme.outlineVariant) : null,
      ),
      child: Column(
        children: [
          InkWell(
            key: Key('end-toggle-${row.id}'),
            borderRadius: BorderRadius.circular(24),
            onTap: expandable ? onToggle : null,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Row(
                children: [
                  CircleAvatar(
                    radius: 18,
                    backgroundColor: row.rank == 1
                        ? GameColors.mint
                        : scheme.surfaceContainerHigh,
                    child: Text(
                      digits(row.rank),
                      style: AppTypography.labelLg,
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          l10n.gamesResPlayerLine(row.name, row.score),
                          style: AppTypography.titleMd,
                        ),
                        if (!open && notDone > 0)
                          _Chip(
                            text: l10n.gamesResNotDoneChip(notDone),
                            color: const Color(0xFFFCDAD7),
                            textColor: GameColors.danger,
                          )
                        else if (!open && passes > 0)
                          _Chip(
                            text: l10n.gamesResPassesChip(passes),
                            color: scheme.surfaceContainerHigh,
                            textColor: scheme.onSurfaceVariant,
                          ),
                      ],
                    ),
                  ),
                  if (expandable)
                    Icon(open ? Icons.expand_less : Icons.expand_more),
                ],
              ),
            ),
          ),
          if (open && result != null) _Breakdown(result: result),
        ],
      ),
    );
  }
}

class _Chip extends StatelessWidget {
  const _Chip({
    required this.text,
    required this.color,
    required this.textColor,
  });

  final String text;
  final Color color;
  final Color textColor;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(top: 6),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      decoration: BoxDecoration(
        color: color,
        borderRadius: BorderRadius.circular(16),
      ),
      child: Text(
        text,
        style: AppTypography.bodySm.copyWith(color: textColor),
      ),
    );
  }
}

IconData _statIcon(String key) => switch (key) {
  'truths' || 'guessed' || 'unique' || 'unique_answers' => Icons.check_circle_outline,
  'dares' => Icons.bolt,
  'passes' || 'swapped' => Icons.skip_next_outlined,
  'not_done' || 'failed' || 'rejected' || 'rejected_answers' => Icons.cancel_outlined,
  'votes_against' => Icons.thumb_down_outlined,
  'timed_out' => Icons.timer_off_outlined,
  _ => Icons.circle_outlined,
};

/// The lines of the breakdown and a thin stacked bar of the points.
class _Breakdown extends StatelessWidget {
  const _Breakdown({required this.result});

  final PlayerResult result;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final lines = <({String key, String text})>[];
    final seen = <String>{};
    for (final p in result.parts) {
      final label = statLabel(l10n, p.key);
      if (label == null) continue;
      seen.add(p.key);
      final total = p.points;
      lines.add((
        key: p.key,
        text: total != null && total > 0 && p.count > 0 && total % p.count == 0
            ? l10n.gamesResTimes(label, p.count, total ~/ p.count, total)
            : l10n.gamesResCount(label, p.count),
      ));
    }
    for (final e in result.stats.entries) {
      if (seen.contains(e.key)) continue;
      final label = statLabel(l10n, e.key);
      if (label == null) continue;
      lines.add((key: e.key, text: l10n.gamesResCount(label, e.value)));
    }
    final weights = [
      for (final p in result.parts)
        if ((p.points ?? 0) > 0) p,
    ];
    const colors = [GameColors.emerald, Color(0xFFE3B8A6), Color(0xFFD6CCC8)];
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
      child: Column(
        key: Key('end-breakdown-${result.playerId}'),
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Divider(),
          for (final line in lines)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Row(
                children: [
                  Icon(
                    _statIcon(line.key),
                    size: 22,
                    color: switch (line.key) {
                      'not_done' || 'failed' => GameColors.danger,
                      'truths' || 'guessed' || 'unique' => GameColors.emerald,
                      _ => scheme.onSurfaceVariant,
                    },
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(line.text, style: AppTypography.bodyMd),
                  ),
                ],
              ),
            ),
          if (weights.isNotEmpty) ...[
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: SizedBox(
                height: 8,
                child: Row(
                  key: const Key('end-stacked-bar'),
                  children: [
                    for (final (i, p) in weights.indexed)
                      Expanded(
                        flex: p.points!,
                        child: ColoredBox(
                          color: colors[i % colors.length],
                          child: const SizedBox.expand(),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
