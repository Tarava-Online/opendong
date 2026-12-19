import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_typography.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'games_text.dart';

/// How long the charts take to grow.
const resultsRevealDuration = Duration(milliseconds: 600);

/// One row of the results, from a server `results` entry or, against an old
/// server, from the score of a player.
class ResultRow {
  const ResultRow({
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

/// The rows of [room], best first.
List<ResultRow> resultRows(Room room) {
  final results = room.view?.results;
  if (results != null && results.isNotEmpty) {
    final sorted = [...results]..sort((a, b) => a.rank.compareTo(b.rank));
    return [
      for (final (i, r) in sorted.indexed)
        ResultRow(
          id: r.playerId,
          name: room.player(r.playerId)?.name ?? '',
          score: r.score,
          rank: r.rank > 0 ? r.rank : i + 1,
          result: r,
        ),
    ];
  }
  final players = [...room.players]..sort((a, b) => b.score.compareTo(a.score));
  return [
    for (final (i, p) in players.indexed)
      ResultRow(id: p.id, name: p.name, score: p.score, rank: i + 1),
  ];
}

/// Gives [builder] a value that goes from 0 to 1 in [resultsRevealDuration].
/// With reduced motion (or [animate] false) it is 1 from the first frame.
class Reveal extends StatefulWidget {
  const Reveal({required this.builder, this.animate = true, super.key});

  final Widget Function(BuildContext context, double t) builder;
  final bool animate;

  @override
  State<Reveal> createState() => _RevealState();
}

class _RevealState extends State<Reveal> with SingleTickerProviderStateMixin {
  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: resultsRevealDuration,
  );
  late final Animation<double> _curve = CurvedAnimation(
    parent: _controller,
    curve: Curves.easeOutCubic,
  );
  bool _started = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final still =
        !widget.animate ||
        (MediaQuery.maybeDisableAnimationsOf(context) ?? false);
    if (still) {
      _controller.value = 1;
    } else if (!_started) {
      _controller.forward();
    }
    _started = true;
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
    animation: _curve,
    builder: (context, _) => widget.builder(context, _curve.value),
  );
}

/// A rounded-top bar of the podium, as tall as its box times [progress].
class PodiumBarPainter extends CustomPainter {
  const PodiumBarPainter({required this.color, required this.progress});

  final Color color;
  final double progress;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Rect.fromLTWH(0, 0, size.width, size.height);
    canvas.drawRRect(
      RRect.fromRectAndCorners(
        rect,
        topLeft: const Radius.circular(28),
        topRight: const Radius.circular(28),
      ),
      Paint()..color = color,
    );
  }

  @override
  bool shouldRepaint(PodiumBarPainter old) =>
      old.color != color || old.progress != progress;
}

/// The crown over the winner.
class CrownPainter extends CustomPainter {
  const CrownPainter({required this.fill, required this.stroke});

  final Color fill;
  final Color stroke;

  @override
  void paint(Canvas canvas, Size size) {
    final sx = size.width / 36;
    final sy = size.height / 26;
    final path = Path()
      ..moveTo(3 * sx, 24 * sy)
      ..lineTo(2 * sx, 8 * sy)
      ..lineTo(10 * sx, 15 * sy)
      ..lineTo(18 * sx, 3 * sy)
      ..lineTo(26 * sx, 15 * sy)
      ..lineTo(34 * sx, 8 * sy)
      ..lineTo(33 * sx, 24 * sy)
      ..close();
    canvas.drawPath(path, Paint()..color = fill);
    canvas.drawPath(
      path,
      Paint()
        ..color = stroke
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2
        ..strokeJoin = StrokeJoin.round,
    );
  }

  @override
  bool shouldRepaint(CrownPainter old) =>
      old.fill != fill || old.stroke != stroke;
}

/// The first three: the winner in the middle on the tallest bar, with a crown;
/// the bars grow when the chart appears.
class PodiumChart extends StatelessWidget {
  const PodiumChart({
    required this.rows,
    required this.tone,
    this.animate = true,
    super.key,
  });

  final List<ResultRow> rows;
  final GameTone tone;
  final bool animate;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final top = rows.length > 3 ? rows.sublist(0, 3) : rows;
    final maxScore = top.fold<int>(0, (m, r) => r.score > m ? r.score : m);
    // Second, first, third: the order the podium is drawn in.
    final order = [if (top.length > 1) 1, 0, if (top.length > 2) 2];
    final fills = [
      tone.accentSoft,
      Color.alphaBlend(tone.series[1].withValues(alpha: 0.30), cardColor(scheme)),
      Color.alphaBlend(tone.series[2].withValues(alpha: 0.38), cardColor(scheme)),
    ];
    final inks = [tone.onAccentSoft, scheme.onSurface, scheme.onSurface];

    Widget place(BuildContext context, int i, double t) {
      final row = top[i];
      final first = i == 0;
      final double full = 64 + (maxScore <= 0 ? 0 : 84 * row.score / maxScore);
      return Expanded(
        child: KeyedSubtree(
          key: Key('end-score-${row.id}'),
          child: Semantics(
            container: true,
            label: l10n.gamesResPodiumItem(row.rank, row.name, row.score),
            child: ExcludeSemantics(
              child: Column(
                key: Key('podium-${i + 1}'),
                mainAxisSize: MainAxisSize.min,
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  if (first)
                    SizedBox(
                      width: 36,
                      height: 26,
                      child: CustomPaint(
                        key: const Key('podium-crown'),
                        painter: CrownPainter(
                          fill: tone.accent,
                          stroke: tone.ink,
                        ),
                      ),
                    )
                  else
                    const SizedBox(height: 26),
                  const SizedBox(height: 4),
                  PlayerDot(
                    name: row.name,
                    radius: first ? 34 : 28,
                    ring: first ? tone.accent : tone.series[i == 1 ? 1 : 2],
                  ),
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 4),
                    child: Text(
                      row.name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.titleMd.copyWith(
                        color: scheme.onSurface,
                      ),
                    ),
                  ),
                  SizedBox(
                    height: full * t,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 4),
                      child: CustomPaint(
                        key: Key('podium-bar-${i + 1}'),
                        painter: PodiumBarPainter(
                          color: fills[i],
                          progress: t,
                        ),
                        child: ClipRect(
                          // Laid out at full height, cut by the growing box.
                          child: OverflowBox(
                            alignment: Alignment.topCenter,
                            minHeight: full,
                            maxHeight: full,
                            child: Opacity(
                              opacity: t,
                              child: Column(
                                mainAxisAlignment:
                                    MainAxisAlignment.spaceBetween,
                                children: [
                                  Padding(
                                    padding: const EdgeInsets.only(top: 10),
                                    child: Container(
                                      width: 30,
                                      height: 30,
                                      alignment: Alignment.center,
                                      decoration: BoxDecoration(
                                        shape: BoxShape.circle,
                                        color: first
                                            ? tone.accent
                                            : scheme.surfaceContainerHighest,
                                      ),
                                      child: Text(
                                        digits(row.rank),
                                        style: AppTypography.labelLg.copyWith(
                                          color: first
                                              ? GamePalette.onAccent
                                              : scheme.onSurface,
                                        ),
                                      ),
                                    ),
                                  ),
                                  Padding(
                                    padding: const EdgeInsets.only(bottom: 10),
                                    child: Text(
                                      digits(row.score),
                                      style: AppTypography.headlineLg.copyWith(
                                        color: inks[i],
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    return Reveal(
      animate: animate,
      builder: (context, t) => SizedBox(
        key: const Key('end-podium'),
        height: 372,
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [for (final i in order) place(context, i, t)],
        ),
      ),
    );
  }
}

/// The players from the fourth on, one row each.
class RestRows extends StatelessWidget {
  const RestRows({required this.rows, required this.tone, super.key});

  final List<ResultRow> rows;
  final GameTone tone;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Column(
      children: [
        for (final row in rows)
          Container(
            key: Key('end-score-${row.id}'),
            margin: const EdgeInsets.only(top: 8),
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
            decoration: BoxDecoration(
              color: scheme.surfaceContainer,
              borderRadius: BorderRadius.circular(20),
            ),
            child: Semantics(
              container: true,
              label: l10n.gamesResPodiumItem(row.rank, row.name, row.score),
              child: ExcludeSemantics(
                child: Row(
                  children: [
                    CircleAvatar(
                      radius: 16,
                      backgroundColor: scheme.surfaceContainerHighest,
                      child: Text(
                        digits(row.rank),
                        style: AppTypography.labelLg.copyWith(
                          color: scheme.onSurface,
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    PlayerDot(name: row.name, radius: 18),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text(
                        row.name,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: AppTypography.titleMd,
                      ),
                    ),
                    Text(
                      digits(row.score),
                      style: AppTypography.headlineMd.copyWith(
                        color: scheme.onSurface,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
      ],
    );
  }
}

/// A horizontal bar cut in parts of [values] (shares of the whole bar); the
/// parts grow from the start edge with [progress].
class StackedBarPainter extends CustomPainter {
  const StackedBarPainter({
    required this.values,
    required this.colors,
    required this.track,
    required this.progress,
    required this.rtl,
  });

  final List<double> values;
  final List<Color> colors;
  final Color track;
  final double progress;
  final bool rtl;

  @override
  void paint(Canvas canvas, Size size) {
    final radius = Radius.circular(size.height / 2);
    final full = RRect.fromRectAndRadius(Offset.zero & size, radius);
    canvas.drawRRect(full, Paint()..color = track);
    final total = values.fold<double>(0, (a, b) => a + b);
    if (total <= 0) return;
    canvas.save();
    canvas.clipRRect(full);
    var x = 0.0;
    for (final (i, v) in values.indexed) {
      if (v <= 0) continue;
      final w = size.width * (v / total) * progress;
      final left = rtl ? size.width - x - w : x;
      canvas.drawRect(
        Rect.fromLTWH(left, 0, w, size.height),
        Paint()..color = colors[i % colors.length],
      );
      x += w;
    }
    // A thin gap between the parts.
    var edge = 0.0;
    final gap = Paint()
      ..color = track
      ..strokeWidth = 2;
    for (final (i, v) in values.indexed) {
      if (v <= 0) continue;
      edge += size.width * (v / total) * progress;
      if (i < values.length - 1 && edge < size.width - 1) {
        final gx = rtl ? size.width - edge : edge;
        canvas.drawLine(Offset(gx, 0), Offset(gx, size.height), gap);
      }
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(StackedBarPainter old) =>
      old.progress != progress ||
      old.track != track ||
      old.rtl != rtl ||
      old.values.length != values.length ||
      !_same(old.values, values);

  static bool _same(List<double> a, List<double> b) {
    for (var i = 0; i < a.length; i++) {
      if (a[i] != b[i]) return false;
    }
    return true;
  }
}

IconData _statIcon(String key) => switch (key) {
  'truths' ||
  'guessed' ||
  'unique' ||
  'unique_answers' => Icons.check_circle_outline,
  'dares' => Icons.bolt,
  'passes' || 'swapped' => Icons.skip_next_outlined,
  'not_done' ||
  'failed' ||
  'rejected' ||
  'rejected_answers' => Icons.cancel_outlined,
  'votes_against' => Icons.thumb_down_outlined,
  'timed_out' => Icons.timer_off_outlined,
  _ => Icons.circle_outlined,
};

/// The keys of the parts that every bar of [rows] is cut in, in the order they
/// are first seen: the parts this build can name and that earned points
/// (passes and the like are told in the lines, not drawn).
List<String> chartKeys(AppLocalizations l10n, List<ResultRow> rows) {
  final keys = <String>[];
  for (final row in rows) {
    for (final p in row.result?.parts ?? const <ResultPart>[]) {
      if ((p.points ?? p.count) <= 0) continue;
      if (statLabel(l10n, p.key) == null || keys.contains(p.key)) continue;
      keys.add(p.key);
    }
  }
  return keys;
}

/// One bar per player cut in the parts of their result (truths and dares, ...)
/// with a legend. Tapping a bar opens the lines of that player.
class StackedBarsChart extends StatelessWidget {
  const StackedBarsChart({
    required this.rows,
    required this.tone,
    this.open = const {},
    this.onToggle,
    this.animate = true,
    super.key,
  });

  /// Only the rows that have a result.
  final List<ResultRow> rows;
  final GameTone tone;
  final Set<String> open;
  final void Function(ResultRow row)? onToggle;
  final bool animate;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final rtl = Directionality.of(context) == TextDirection.rtl;
    final keys = chartKeys(l10n, rows);
    final colors = tone.series;
    Color colorOf(int i) => colors[i % colors.length];
    return Reveal(
      animate: animate,
      builder: (context, t) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            l10n.gamesResChartTitle,
            style: AppTypography.headlineMd.copyWith(color: scheme.onSurface),
          ),
          const SizedBox(height: 12),
          Wrap(
            key: const Key('end-legend'),
            spacing: 16,
            runSpacing: 6,
            children: [
              for (final (i, k) in keys.indexed)
                Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 14,
                      height: 14,
                      decoration: BoxDecoration(
                        color: colorOf(i),
                        shape: BoxShape.circle,
                      ),
                    ),
                    const SizedBox(width: 6),
                    Text(
                      statLabel(l10n, k)!,
                      style: AppTypography.bodySm.copyWith(
                        color: scheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
            ],
          ),
          const SizedBox(height: 8),
          for (final row in rows) ..._row(context, row, keys, t, rtl),
        ],
      ),
    );
  }

  List<Widget> _row(
    BuildContext context,
    ResultRow row,
    List<String> keys,
    double t,
    bool rtl,
  ) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final result = row.result!;
    final counts = [
      for (final k in keys)
        result.parts
            .where((p) => p.key == k)
            .fold<int>(0, (a, p) => a + p.count),
    ];
    final label = l10n.gamesResBarLabel(
      row.name,
      [
        for (final (i, k) in keys.indexed)
          l10n.gamesResCount(statLabel(l10n, k)!, counts[i]),
      ].join('، '),
    );
    final isOpen = open.contains(row.id);
    final notDone = result.stats['not_done'] ?? 0;
    final passes = result.stats['passes'] ?? 0;
    return [
      Semantics(
        label: label,
        button: onToggle != null,
        excludeSemantics: true,
        onTap: onToggle == null ? null : () => onToggle!(row),
        child: InkWell(
          key: Key('end-toggle-${row.id}'),
          borderRadius: BorderRadius.circular(16),
          onTap: onToggle == null ? null : () => onToggle!(row),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Row(
              children: [
                SizedBox(
                  width: 64,
                  child: Text(
                    row.name,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.labelLg.copyWith(
                      color: scheme.onSurface,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: SizedBox(
                    height: 24,
                    child: CustomPaint(
                      key: Key('end-bar-${row.id}'),
                      painter: StackedBarPainter(
                        values: [for (final c in counts) c.toDouble()],
                        colors: tone.series,
                        track: scheme.surfaceContainerHigh,
                        progress: t,
                        rtl: rtl,
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                SizedBox(
                  width: 56,
                  child: Text(
                    counts.map(digits).join(' / '),
                    textAlign: TextAlign.center,
                    style: AppTypography.bodySm.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
      if (!isOpen && notDone > 0)
        _Chip(
          text: l10n.gamesResNotDoneChip(notDone),
          color: scheme.errorContainer,
          textColor: scheme.onErrorContainer,
        )
      else if (!isOpen && passes > 0)
        _Chip(
          text: l10n.gamesResPassesChip(passes),
          color: scheme.surfaceContainerHigh,
          textColor: scheme.onSurfaceVariant,
        ),
      if (isOpen) _Breakdown(result: result, tone: tone),
    ];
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
  Widget build(BuildContext context) => Align(
    alignment: AlignmentDirectional.centerStart,
    child: Container(
      margin: const EdgeInsets.only(bottom: 4),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      decoration: BoxDecoration(
        color: color,
        borderRadius: BorderRadius.circular(16),
      ),
      child: Text(
        text,
        style: AppTypography.bodySm.copyWith(color: textColor),
      ),
    ),
  );
}

/// The lines of one player's result.
class _Breakdown extends StatelessWidget {
  const _Breakdown({required this.result, required this.tone});

  final PlayerResult result;
  final GameTone tone;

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
    return Container(
      key: Key('end-breakdown-${result.playerId}'),
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      decoration: BoxDecoration(
        color: scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(16),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final line in lines)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(
                children: [
                  Icon(
                    _statIcon(line.key),
                    size: 20,
                    color: switch (line.key) {
                      'not_done' || 'failed' => scheme.error,
                      'truths' || 'guessed' || 'unique' => tone.second,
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
        ],
      ),
    );
  }
}

IconData _awardIcon(String key) => switch (key) {
  'bravest' => Icons.local_fire_department_outlined,
  'most_honest' => Icons.favorite_border,
  'most_passes' => Icons.skip_next_outlined,
  'best_actor' => Icons.theater_comedy_outlined,
  'most_unique' => Icons.auto_awesome_outlined,
  _ => Icons.star_border,
};

/// The awards as cards in a row.
class AwardCards extends StatelessWidget {
  const AwardCards({required this.awards, required this.tone, super.key});

  final List<({String key, String text})> awards;
  final GameTone tone;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Wrap(
      key: const Key('end-awards'),
      alignment: WrapAlignment.center,
      spacing: 10,
      runSpacing: 10,
      children: [
        for (final a in awards)
          Container(
            key: Key('award-${a.key}'),
            constraints: const BoxConstraints(minWidth: 96, maxWidth: 150),
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 14),
            decoration: BoxDecoration(
              color: scheme.surfaceContainer,
              borderRadius: BorderRadius.circular(20),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                ExcludeSemantics(
                  child: Icon(_awardIcon(a.key), size: 30, color: tone.second),
                ),
                const SizedBox(height: 8),
                Text(
                  a.text,
                  textAlign: TextAlign.center,
                  style: AppTypography.labelLg.copyWith(
                    color: scheme.onSurface,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}
