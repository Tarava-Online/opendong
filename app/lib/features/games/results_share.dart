import 'package:flutter/material.dart';

import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_colors.dart';
import '../../theme/app_theme.dart';
import '../../theme/app_typography.dart';
import '../fal/fal_share.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'games_text.dart';
import 'results_charts.dart';

/// The results as plain text, for a share sheet that cannot take a picture.
String resultsShareText({
  required AppLocalizations l10n,
  required String title,
  required String summary,
  required List<ResultRow> rows,
  required List<({String key, String text})> awards,
}) {
  return [
    title,
    summary,
    '',
    for (final r in rows) '${digits(r.rank)}. ${l10n.gamesResPlayerLine(r.name, r.score)}',
    if (awards.isNotEmpty) '',
    for (final a in awards) a.text,
    '',
    l10n.falShareFooter,
  ].join('\n');
}

/// The picture that is shared: laid out at 360 logical pixels and scaled to
/// the width of the share pipeline, in the light theme, whatever the theme,
/// language direction or text scale of the phone.
class ResultsShareCard extends StatelessWidget {
  const ResultsShareCard({
    required this.title,
    required this.summary,
    required this.rows,
    required this.awards,
    required this.footer,
    super.key,
  });

  final String title;
  final String summary;
  final List<ResultRow> rows;
  final List<({String key, String text})> awards;
  final String footer;

  @override
  Widget build(BuildContext context) {
    final tone = GamePalette.of(GamePalette.results, Brightness.light);
    final withResults = [
      for (final r in rows)
        if (r.result != null && r.result!.parts.isNotEmpty) r,
    ];
    return MediaQuery(
      data: MediaQuery.of(context).copyWith(
        textScaler: TextScaler.noScaling,
        disableAnimations: true,
      ),
      child: Directionality(
        textDirection: TextDirection.rtl,
        child: Theme(
          data: AppTheme.light,
          child: Material(
            color: AppColors.light.surface,
            child: SizedBox(
              width: FalShareCard.width,
              child: FittedBox(
                fit: BoxFit.fitWidth,
                child: SizedBox(
                  width: 360,
                  child: Padding(
                    padding: const EdgeInsets.all(20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Text(
                          title,
                          key: const Key('share-title'),
                          textAlign: TextAlign.center,
                          style: AppTypography.headlineLg.copyWith(
                            color: AppColors.light.onSurface,
                          ),
                        ),
                        Text(
                          summary,
                          textAlign: TextAlign.center,
                          style: AppTypography.bodyMd.copyWith(
                            color: AppColors.light.onSurfaceVariant,
                          ),
                        ),
                        const SizedBox(height: 16),
                        if (rows.isNotEmpty)
                          PodiumChart(rows: rows, tone: tone, animate: false),
                        if (rows.length > 3)
                          RestRows(rows: rows.sublist(3), tone: tone),
                        if (withResults.isNotEmpty) ...[
                          const SizedBox(height: 16),
                          Container(
                            padding: const EdgeInsets.all(16),
                            decoration: BoxDecoration(
                              color: AppColors.light.surfaceContainerLowest,
                              borderRadius: BorderRadius.circular(28),
                              boxShadow: softShadow,
                            ),
                            child: StackedBarsChart(
                              rows: withResults,
                              tone: tone,
                              animate: false,
                            ),
                          ),
                        ],
                        if (awards.isNotEmpty) ...[
                          const SizedBox(height: 16),
                          AwardCards(awards: awards, tone: tone),
                        ],
                        const SizedBox(height: 16),
                        Text(
                          footer,
                          textAlign: TextAlign.center,
                          style: AppTypography.bodySm.copyWith(
                            color: AppColors.light.onSurfaceVariant,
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
      ),
    );
  }
}
