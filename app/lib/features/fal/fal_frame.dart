import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The fixed scene of the fal (it does not follow the light or dark theme,
/// like a game screen): deep lapis, soft gold, ivory, and a parchment page.
const falLapis = Color(0xFF14213D);
const falLapisDeep = Color(0xFF0E1830);
const falGold = Color(0xFFC9A24B);
const falIvory = Color(0xFFF4EBD3);
const falInk = Color(0xFF2B1B0E);
const falInkMuted = Color(0xFF6B5638);
const falParchment = Color(0xFFF2E6C8);

/// Measures of `assets/fal/frame.webp` (1024 x 1536), in its own pixels.
const _srcWidth = 1024.0;
const _srcHeight = 1536.0;
const _bandHeight = 176.0; // the ornamented top and bottom bands
const _sideWidth = 150.0; // the side borders
const _tileHeight = 230.0; // one repeat of the side border

/// The decoded frame. A failure is not an error for the screen: the page then
/// draws a plain gold-edged border.
final falFrameProvider = FutureProvider<ui.Image>((ref) async {
  final data = await rootBundle.load('assets/fal/frame.webp');
  final codec = await ui.instantiateImageCodec(data.buffer.asUint8List());
  final frame = await codec.getNextFrame();
  codec.dispose();
  return frame.image;
});

/// The side padding of a page, as a share of its width, for pages that hold
/// text only: the text area is 70 % of the width, and the side ornaments
/// (150 of 1024 source pixels, 14.6 %) stay clear of it.
const falPoemSidePadding = 0.15;

/// The longest hemistich (in characters) that is made to fit on one line.
const falFitMaxChars = 45;

/// The smallest poem font as a share of the largest: 13 of 16.
const falMinFontRatio = 13 / 16;

/// The start indent of a second hemistich, in ems.
const falIndentEm = 1.6;

/// A hemistich to be measured; [indented] is true for a second hemistich.
typedef FalFitLine = ({String text, bool indented});

/// The result of [fitFalFontSize].
typedef FalFit = ({double size, double indentEm});

/// The one font size for a whole poem: the largest size between [minSize] and
/// [maxSize] at which every line of up to [falFitMaxChars] characters stays on
/// one line in [width]. A longer line does not take part (it wraps), and a
/// line that does not fit even at [minSize] wraps at [minSize].
///
/// An indented line starts [falIndentEm] in. If that is what keeps a line from
/// fitting at [minSize], the indent of the whole poem is cut down to the room
/// the tightest line leaves (never below none), so a hemistich is not wrapped
/// for the sake of its indent.
FalFit fitFalFontSize({
  required TextStyle base,
  required TextScaler textScaler,
  required double width,
  required double maxSize,
  required double minSize,
  required Iterable<FalFitLine> lines,
}) {
  final fit = [
    for (final l in lines)
      if (l.text.isNotEmpty && l.text.characters.length <= falFitMaxChars) l,
  ];
  if (fit.isEmpty || !width.isFinite || minSize >= maxSize) {
    return (size: maxSize, indentEm: falIndentEm);
  }
  TextPainter paint(FalFitLine l, double size) => TextPainter(
    text: TextSpan(text: l.text, style: base.copyWith(fontSize: size)),
    textDirection: TextDirection.rtl,
    textScaler: textScaler,
    maxLines: 1,
  );
  bool fits(double size) {
    for (final l in fit) {
      final painter = paint(l, size)
        ..layout(maxWidth: width - (l.indented ? falIndentEm * size : 0));
      final over = painter.didExceedMaxLines;
      painter.dispose();
      if (over) return false;
    }
    return true;
  }

  final step = maxSize / 32;
  for (var size = maxSize; size > minSize + 0.001; size -= step) {
    if (fits(size)) return (size: size, indentEm: falIndentEm);
  }
  if (fits(minSize)) return (size: minSize, indentEm: falIndentEm);
  // At the smallest size: keep what the indent allows.
  var slack = double.infinity;
  for (final l in fit) {
    final painter = paint(l, minSize)..layout();
    final room = width - painter.width;
    painter.dispose();
    if (!l.indented && room < 0) {
      return (size: minSize, indentEm: falIndentEm);
    }
    if (l.indented && room < slack) slack = room;
  }
  final em = (slack / minSize).clamp(0.0, falIndentEm);
  return (size: minSize, indentEm: em);
}

/// A parchment page inside the illuminated frame. The ornaments keep their
/// proportions at every height: the top and bottom bands are drawn once and the
/// side borders repeat, so a long poem grows the page without stretching them.
class FalFrame extends StatelessWidget {
  const FalFrame({
    required this.child,
    this.image,
    this.minAspect = 0,
    this.sidePadding = 0.165,
    super.key,
  });

  final Widget child;
  final ui.Image? image;

  /// The least height as a multiple of the width.
  final double minAspect;

  /// The padding on each side, as a share of the width.
  final double sidePadding;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final width = constraints.maxWidth;
        final scale = width / _srcWidth;
        final band = _bandHeight * scale;
        return CustomPaint(
          painter: _FramePainter(image),
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: width * minAspect),
            child: Padding(
              padding: EdgeInsets.fromLTRB(
                width * sidePadding,
                band + width * 0.035,
                width * sidePadding,
                band + width * 0.035,
              ),
              child: child,
            ),
          ),
        );
      },
    );
  }
}

class _FramePainter extends CustomPainter {
  const _FramePainter(this.image);

  final ui.Image? image;

  @override
  void paint(Canvas canvas, Size size) {
    final scale = size.width / _srcWidth;
    final band = _bandHeight * scale;
    final side = _sideWidth * scale;
    final img = image;
    if (img == null) {
      _plain(canvas, size, band, side);
      return;
    }
    final k = img.width / _srcWidth;
    final paint = Paint()
      ..filterQuality = FilterQuality.medium
      ..isAntiAlias = true;
    canvas.drawRect(Offset.zero & size, Paint()..color = falParchment);
    canvas.drawImageRect(
      img,
      Rect.fromLTWH(0, 0, _srcWidth * k, _bandHeight * k),
      Rect.fromLTWH(0, 0, size.width, band),
      paint,
    );
    canvas.drawImageRect(
      img,
      Rect.fromLTWH(0, (_srcHeight - _bandHeight) * k, _srcWidth * k, _bandHeight * k),
      Rect.fromLTWH(0, size.height - band, size.width, band),
      paint,
    );
    final tile = _tileHeight * scale;
    final end = size.height - band;
    for (var y = band; y < end - 0.5; y += tile) {
      final h = (end - y).clamp(0.0, tile);
      final srcH = h / scale * k;
      canvas.drawImageRect(
        img,
        Rect.fromLTWH(0, _bandHeight * k, _sideWidth * k, srcH),
        Rect.fromLTWH(0, y, side, h),
        paint,
      );
      canvas.drawImageRect(
        img,
        Rect.fromLTWH((_srcWidth - _sideWidth) * k, _bandHeight * k, _sideWidth * k, srcH),
        Rect.fromLTWH(size.width - side, y, side, h),
        paint,
      );
    }
  }

  /// Before the picture is decoded, or if it cannot be.
  void _plain(Canvas canvas, Size size, double band, double side) {
    canvas.drawRect(Offset.zero & size, Paint()..color = falLapis);
    final inner = Rect.fromLTRB(
      side * 0.92,
      band * 0.96,
      size.width - side * 0.92,
      size.height - band * 0.96,
    );
    canvas.drawRect(inner, Paint()..color = falParchment);
    canvas.drawRect(
      inner,
      Paint()
        ..color = falGold
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );
  }

  @override
  bool shouldRepaint(_FramePainter old) => old.image != image;
}
