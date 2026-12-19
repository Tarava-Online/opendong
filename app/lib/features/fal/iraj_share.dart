import 'dart:ui' as ui;

import 'package:flutter/material.dart';

import '../../games/iraj_models.dart';
import '../../theme/app_typography.dart';
import 'fal_frame.dart';

/// The most blocks (couplets, centred lines, paragraphs) a shared card holds.
const irajShareMaxBlocks = 12;

/// The blocks that go on the card, and whether the poem goes on after them.
({List<IrajBlock> blocks, bool more}) irajShareBlocks(IrajPoem poem) {
  final all = poem.blocks;
  return (
    blocks: all.take(irajShareMaxBlocks).toList(),
    more: all.length > irajShareMaxBlocks,
  );
}

/// The poem as plain text, for a share sheet that cannot take a picture.
String irajShareText({required String heading, required IrajPoem poem}) {
  final cut = irajShareBlocks(poem);
  return [
    heading,
    if (poem.title.isNotEmpty) poem.title,
    '',
    for (final b in cut.blocks)
      [b.first, ?b.second].where((s) => s.isNotEmpty).join('\n'),
    if (cut.more) '…',
  ].join('\n');
}

/// The lines of an Iraj poem on the manuscript page: a couplet has its second
/// line indented, a centred line sits in the middle, a paragraph runs on.
class IrajVerses extends StatelessWidget {
  const IrajVerses({
    required this.blocks,
    required this.fontSize,
    this.more = false,
    super.key,
  });

  final List<IrajBlock> blocks;
  final double fontSize;

  /// Show «…» under the lines: the poem is cut here.
  final bool more;

  @override
  Widget build(BuildContext context) {
    final base = AppTypography.bodyMd.copyWith(
      fontFamily: AppTypography.bodyFamily,
      fontWeight: FontWeight.w600,
      fontSize: fontSize,
      height: 1.95,
      color: falInk,
    );
    final scaler = MediaQuery.textScalerOf(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        // One size for the whole poem, as in [FalVerses]; a centred line or a
        // paragraph has no indent.
        final fit = fitFalFontSize(
          base: base,
          textScaler: scaler,
          width: constraints.maxWidth,
          maxSize: fontSize,
          minSize: fontSize * falMinFontRatio,
          lines: [
            for (final b in blocks)
              if (b.kind == IrajBlockKind.couplet) ...[
                (text: b.first, indented: false),
                if (b.second != null)
                  (text: b.second!, indented: b.first.isNotEmpty),
              ] else
                (text: b.first, indented: false),
          ],
        );
        return _lines(base.copyWith(fontSize: fit.size), fit);
      },
    );
  }

  Widget _lines(TextStyle style, FalFit fit) {
    final fontSize = fit.size;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final b in blocks)
          Padding(
            padding: EdgeInsets.symmetric(vertical: fontSize * 0.35),
            child: switch (b.kind) {
              IrajBlockKind.couplet => Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (b.first.isNotEmpty) Text(b.first, style: style),
                  if (b.second != null)
                    Padding(
                      padding: EdgeInsetsDirectional.only(
                        start: b.first.isEmpty ? 0 : fontSize * fit.indentEm,
                      ),
                      child: Text(b.second!, style: style),
                    ),
                ],
              ),
              IrajBlockKind.centred => Text(
                b.first,
                textAlign: TextAlign.center,
                style: style,
              ),
              IrajBlockKind.paragraph => Text(b.first, style: style),
            },
          ),
        if (more)
          Text(
            '…',
            key: const Key('iraj-more'),
            textAlign: TextAlign.center,
            style: style,
          ),
      ],
    );
  }
}

/// The picture that is shared, laid out like [FalShareCard]: a fixed width,
/// whatever the text scale or theme.
class IrajShareCard extends StatelessWidget {
  const IrajShareCard({
    required this.poem,
    required this.heading,
    required this.footer,
    this.image,
    super.key,
  });

  static const width = 1080.0;

  final IrajPoem poem;
  final String heading;
  final String footer;
  final ui.Image? image;

  @override
  Widget build(BuildContext context) {
    final cut = irajShareBlocks(poem);
    return MediaQuery(
      data: MediaQuery.of(context).copyWith(textScaler: TextScaler.noScaling),
      child: Directionality(
        textDirection: TextDirection.rtl,
        child: SizedBox(
          width: width,
          child: DefaultTextStyle(
            style: AppTypography.bodyMd.copyWith(color: falInk),
            child: FalFrame(
              image: image,
              minAspect: 1.5,
              sidePadding: falPoemSidePadding,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    heading,
                    textAlign: TextAlign.center,
                    style: AppTypography.headlineMd.copyWith(
                      fontSize: 56,
                      height: 1.5,
                      color: falInk,
                    ),
                  ),
                  if (poem.title.isNotEmpty)
                    Text(
                      poem.title,
                      textAlign: TextAlign.center,
                      style: AppTypography.titleMd.copyWith(
                        fontSize: 34,
                        color: falInkMuted,
                      ),
                    ),
                  const SizedBox(height: 28),
                  IrajVerses(
                    blocks: cut.blocks,
                    fontSize: 36,
                    more: cut.more,
                  ),
                  const SizedBox(height: 24),
                  Container(height: 2, color: falGold),
                  const SizedBox(height: 24),
                  Text(
                    footer,
                    textAlign: TextAlign.center,
                    style: AppTypography.bodySm.copyWith(
                      fontSize: 24,
                      color: falInkMuted,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
