import 'dart:async';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../theme/app_typography.dart';
import 'fal_frame.dart';
import 'hafez.dart';

/// The verses of a poem, each couplet as two hemistichs with the second one
/// indented, in dark ink. On the screen a couplet can be tapped to show its
/// meaning under it; on the share card [onToggle] is null.
class FalVerses extends StatelessWidget {
  const FalVerses({
    required this.poem,
    required this.fontSize,
    this.expanded = const {},
    this.onToggle,
    this.aiTag,
    super.key,
  });

  final FalPoem poem;
  final double fontSize;
  final Set<int> expanded;
  final void Function(int index)? onToggle;

  /// The tiny label of a meaning written by an AI.
  final String? aiTag;

  @override
  Widget build(BuildContext context) {
    final base = AppTypography.bodyMd.copyWith(
      fontFamily: AppTypography.bodyFamily,
      fontWeight: FontWeight.w600,
      fontSize: fontSize,
      height: 1.95,
      color: falInk,
    );
    final meanings = poem.coupletMeanings;
    final scaler = MediaQuery.textScalerOf(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        // One size for the whole poem: the largest (down to 13/16 of
        // [fontSize]) at which every hemistich of up to 45 characters fits
        // one line.
        final fit = fitFalFontSize(
          base: base,
          textScaler: scaler,
          width: constraints.maxWidth,
          maxSize: fontSize,
          minSize: fontSize * falMinFontRatio,
          lines: [
            for (final v in poem.verses) ...[
              (text: v.first, indented: false),
              (text: v.second, indented: true),
            ],
          ],
        );
        final size = fit.size;
        final style = base.copyWith(fontSize: size);
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (var i = 0; i < poem.verses.length; i++)
              _couplet(
                context,
                i,
                style,
                fit,
                meanings != null && meanings[i].isNotEmpty ? meanings[i] : null,
              ),
          ],
        );
      },
    );
  }

  Widget _couplet(
    BuildContext context,
    int i,
    TextStyle style,
    FalFit fit,
    String? note,
  ) {
    final size = fit.size;
    final verse = poem.verses[i];
    final open = note != null && expanded.contains(i);
    final body = Padding(
      padding: EdgeInsets.symmetric(vertical: size * 0.35),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(verse.first, style: style),
          Padding(
            padding: EdgeInsetsDirectional.only(start: size * fit.indentEm),
            child: Text(verse.second, style: style),
          ),
          if (open)
            Padding(
              key: Key('fal-couplet-meaning-$i'),
              padding: EdgeInsets.only(top: fontSize * 0.3),
              child: Container(
                padding: EdgeInsets.all(fontSize * 0.5),
                decoration: BoxDecoration(
                  color: falGold.withValues(alpha: 0.16),
                  borderRadius: BorderRadius.circular(fontSize * 0.5),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      note,
                      style: AppTypography.bodySm.copyWith(
                        fontSize: fontSize * 0.78,
                        height: 1.7,
                        color: falInkMuted,
                      ),
                    ),
                    if (aiTag != null && (poem.coupletsByAi?[i] ?? false))
                      Padding(
                        padding: EdgeInsets.only(top: fontSize * 0.25),
                        child: Text(
                          aiTag!,
                          key: Key('fal-couplet-ai-$i'),
                          style: AppTypography.labelSm.copyWith(
                            fontSize: fontSize * 0.62,
                            color: falInkMuted,
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
    if (onToggle == null || note == null) return body;
    return InkWell(
      key: Key('fal-verse-$i'),
      borderRadius: BorderRadius.circular(8),
      onTap: () => onToggle!(i),
      child: body,
    );
  }
}

/// The picture that is shared: a fixed width, laid out the same on every
/// phone whatever the text scale or theme.
class FalShareCard extends StatelessWidget {
  const FalShareCard({
    required this.poem,
    required this.heading,
    required this.meaningTitle,
    required this.footer,
    this.forLine,
    this.image,
    super.key,
  });

  /// The width in logical pixels; the picture is made at pixel ratio 1.
  static const width = 1080.0;

  final FalPoem poem;
  final String heading;
  final String? forLine;
  final String meaningTitle;
  final String footer;
  final ui.Image? image;

  @override
  Widget build(BuildContext context) {
    final head = AppTypography.headlineMd.copyWith(
      fontSize: 56,
      height: 1.5,
      color: falInk,
    );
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
                  Text(heading, textAlign: TextAlign.center, style: head),
                  if (forLine != null)
                    Text(
                      forLine!,
                      textAlign: TextAlign.center,
                      style: AppTypography.titleMd.copyWith(
                        fontSize: 34,
                        color: falInkMuted,
                      ),
                    ),
                  const SizedBox(height: 28),
                  FalVerses(poem: poem, fontSize: 36),
                  const SizedBox(height: 24),
                  Container(height: 2, color: falGold),
                  const SizedBox(height: 24),
                  Text(
                    meaningTitle,
                    textAlign: TextAlign.center,
                    style: AppTypography.labelLg.copyWith(
                      fontSize: 32,
                      color: falInkMuted,
                    ),
                  ),
                  const SizedBox(height: 10),
                  Text(
                    poem.meaning,
                    textAlign: TextAlign.center,
                    style: AppTypography.bodyMd.copyWith(
                      fontSize: 32,
                      height: 1.8,
                      color: falInk,
                    ),
                  ),
                  const SizedBox(height: 36),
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

/// Makes the PNG of [card]; [context] is only used to reach the overlay.
typedef CaptureCard =
    Future<Uint8List> Function(BuildContext context, Widget card);

/// Draws [card] off screen, at pixel ratio 1, and returns it as a PNG. The
/// frame picture must already be decoded and inside [card].
final falCaptureProvider = Provider<CaptureCard>((ref) => captureFalCard);

Future<Uint8List> captureFalCard(BuildContext context, Widget card) async {
  final overlay = Overlay.of(context, rootOverlay: true);
  final boundary = GlobalKey();
  final entry = OverlayEntry(
    builder: (context) => Positioned(
      left: -FalShareCard.width * 3,
      top: 0,
      child: IgnorePointer(
        child: ExcludeSemantics(
          // A box of its own size that the card may overflow downwards: the
          // card is as tall as the poem, whatever the screen is.
          child: SizedBox(
            width: FalShareCard.width,
            height: 1,
            child: OverflowBox(
              alignment: Alignment.topLeft,
              minWidth: FalShareCard.width,
              maxWidth: FalShareCard.width,
              minHeight: 0,
              maxHeight: double.infinity,
              child: RepaintBoundary(key: boundary, child: card),
            ),
          ),
        ),
      ),
    ),
  );
  overlay.insert(entry);
  try {
    // One full frame so the card is laid out and painted.
    final done = Completer<void>();
    SchedulerBinding.instance.addPostFrameCallback((_) => done.complete());
    SchedulerBinding.instance.scheduleFrame();
    await done.future;
    final render = boundary.currentContext!.findRenderObject()!
        as RenderRepaintBoundary;
    final image = await render.toImage();
    try {
      final data = await image.toByteData(format: ui.ImageByteFormat.png);
      if (data == null) throw StateError('no picture');
      return data.buffer.asUint8List();
    } finally {
      image.dispose();
    }
  } finally {
    entry.remove();
  }
}
