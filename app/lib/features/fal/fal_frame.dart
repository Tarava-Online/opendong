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

/// A parchment page inside the illuminated frame. The ornaments keep their
/// proportions at every height: the top and bottom bands are drawn once and the
/// side borders repeat, so a long poem grows the page without stretching them.
class FalFrame extends StatelessWidget {
  const FalFrame({
    required this.child,
    this.image,
    this.minAspect = 0,
    super.key,
  });

  final Widget child;
  final ui.Image? image;

  /// The least height as a multiple of the width.
  final double minAspect;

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
                width * 0.165,
                band + width * 0.035,
                width * 0.165,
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
