/// Yalda artwork, drawn in code: no image files, sharp at every size.
library;

import 'dart:math';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';

import '../l10n/gen/app_localizations.dart';
import 'app_tokens.dart';
import 'app_typography.dart';

/// Colours of the drawings. They are pictures, not UI roles, so they are the
/// same by day and by night.
abstract final class YaldaColors {
  static const Color sky = Color(0xFF241445);
  static const Color moon = Color(0xFFF6D88A);
  static const Color star = Color(0xFFFFF3CC);
  static const Color pomegranate = Color(0xFFB4233C);
  static const Color pomegranateDark = Color(0xFF8E1630);
  static const Color seed = Color(0xFFE23D57);
  static const Color pith = Color(0xFFF7DFC0);
  static const Color rind = Color(0xFF1F6B3A);
  static const Color rindLight = Color(0xFFEDF3D6);
  static const Color melon = Color(0xFFE5484D);
  static const Color melonSeed = Color(0xFF2A1216);
  static const Color onSky = Color(0xFFFFFFFF);
  static const Color onSkyMuted = Color(0xFFD9CFF0);
}

void _wholePomegranate(Canvas canvas, Offset c, double r) {
  final fill = Paint()..color = YaldaColors.pomegranate;
  canvas.drawCircle(c, r, fill);
  // The shaded side.
  canvas.drawArc(
    Rect.fromCircle(center: c, radius: r * 0.78),
    pi * 0.15,
    pi * 0.55,
    false,
    Paint()
      ..color = YaldaColors.pomegranateDark
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round
      ..strokeWidth = r * 0.16,
  );
  // The crown.
  final top = c.translate(0, -r * 0.88);
  canvas.drawPath(
    Path()
      ..moveTo(top.dx - r * 0.34, top.dy)
      ..lineTo(top.dx - r * 0.42, top.dy - r * 0.42)
      ..lineTo(top.dx - r * 0.14, top.dy - r * 0.18)
      ..lineTo(top.dx, top.dy - r * 0.48)
      ..lineTo(top.dx + r * 0.14, top.dy - r * 0.18)
      ..lineTo(top.dx + r * 0.42, top.dy - r * 0.42)
      ..lineTo(top.dx + r * 0.34, top.dy)
      ..close(),
    fill,
  );
}

void _cutPomegranate(Canvas canvas, Offset c, double r) {
  canvas.drawCircle(c, r, Paint()..color = YaldaColors.pomegranate);
  canvas.drawCircle(c, r * 0.82, Paint()..color = YaldaColors.pith);
  final seed = Paint()..color = YaldaColors.seed;
  for (final (ring, count) in [(0.58, 11), (0.30, 6)]) {
    for (var i = 0; i < count; i++) {
      final a = 2 * pi * i / count + ring;
      canvas.drawCircle(
        c + Offset(cos(a), sin(a)) * r * ring,
        r * 0.12,
        seed,
      );
    }
  }
  canvas.drawCircle(c, r * 0.11, seed);
}

/// Half a disc with the cut face up; [c] is the middle of the cut edge.
void _melonSlice(Canvas canvas, Offset c, double r) {
  void half(double radius, Color color) => canvas.drawArc(
    Rect.fromCircle(center: c, radius: radius),
    0,
    pi,
    true,
    Paint()..color = color,
  );
  half(r, YaldaColors.rind);
  half(r * 0.86, YaldaColors.rindLight);
  half(r * 0.76, YaldaColors.melon);
  final seed = Paint()..color = YaldaColors.melonSeed;
  for (final offset in const [
    Offset(-0.46, 0.18),
    Offset(-0.18, 0.40),
    Offset(0.16, 0.26),
    Offset(0.45, 0.14),
    Offset(0.02, 0.56),
  ]) {
    canvas.drawOval(
      Rect.fromCenter(center: c + offset * r, width: r * 0.08, height: r * 0.13),
      seed,
    );
  }
}

/// The fruit of the night: a cut pomegranate, a whole one and a melon slice.
class YaldaFruitPainter extends CustomPainter {
  const YaldaFruitPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final h = size.height;
    final w = size.width;
    _melonSlice(canvas, Offset(w * 0.62, h * 0.52), h * 0.42);
    _wholePomegranate(canvas, Offset(w * 0.24, h * 0.62), h * 0.30);
    _cutPomegranate(canvas, Offset(w * 0.52, h * 0.74), h * 0.23);
  }

  @override
  bool shouldRepaint(YaldaFruitPainter oldDelegate) => false;
}

/// The night sky: a crescent and a few stars, on the side away from the text.
class YaldaSkyPainter extends CustomPainter {
  const YaldaSkyPainter({required this.mirrored});

  /// True when the text starts on the left, so the art goes to the right.
  final bool mirrored;

  @override
  void paint(Canvas canvas, Size size) {
    double x(double f) => (mirrored ? 1 - f : f) * size.width;
    canvas.drawRect(Offset.zero & size, Paint()..color = YaldaColors.sky);
    final moon = Offset(x(0.10), size.height * 0.28);
    final r = size.height * 0.17;
    canvas.drawPath(
      Path.combine(
        PathOperation.difference,
        Path()..addOval(Rect.fromCircle(center: moon, radius: r)),
        Path()..addOval(
          Rect.fromCircle(
            center: moon.translate(r * 0.55, -r * 0.3),
            radius: r * 0.9,
          ),
        ),
      ),
      Paint()..color = YaldaColors.moon,
    );
    final star = Paint()..color = YaldaColors.star;
    for (final (fx, fy, s) in const [
      (0.22, 0.14, 1.6),
      (0.31, 0.30, 1.1),
      (0.44, 0.12, 1.3),
      (0.05, 0.60, 1.0),
      (0.55, 0.24, 0.9),
      (0.38, 0.50, 0.8),
    ]) {
      canvas.drawCircle(Offset(x(fx), size.height * fy), s, star);
    }
  }

  @override
  bool shouldRepaint(YaldaSkyPainter oldDelegate) =>
      oldDelegate.mirrored != mirrored;
}

/// The default cover of an event in the Yalda skin, as a PNG.
Future<Uint8List> drawYaldaCover() async {
  const size = Size(320, 125);
  const scale = 3.2;
  final recorder = ui.PictureRecorder();
  final canvas = Canvas(recorder)..scale(scale);
  const YaldaSkyPainter(mirrored: false).paint(canvas, size);
  const fruit = Size(150, 94);
  // In the middle: a cover is cut at its sides or at its top and bottom.
  canvas.translate((size.width - fruit.width) / 2 + 8, 20);
  const YaldaFruitPainter().paint(canvas, fruit);
  final picture = recorder.endRecording();
  final image = await picture.toImage(
    (size.width * scale).round(),
    (size.height * scale).round(),
  );
  picture.dispose();
  final data = await image.toByteData(format: ui.ImageByteFormat.png);
  image.dispose();
  return data!.buffer.asUint8List();
}

/// The fruit alone, for empty places and the splash. Decoration only.
class YaldaFruit extends StatelessWidget {
  const YaldaFruit({required this.height, super.key});

  final double height;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: CustomPaint(
      size: Size(height * 1.6, height),
      painter: const YaldaFruitPainter(),
    ),
  );
}

/// The greeting on the home and login screens.
class YaldaBanner extends StatelessWidget {
  const YaldaBanner({this.onFal, super.key});

  /// When set, the banner has a «take a fal» button that calls it.
  final VoidCallback? onFal;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final rtl = Directionality.of(context) == TextDirection.rtl;
    return ClipRRect(
      borderRadius: BorderRadius.circular(tokens.radiusXl),
      child: CustomPaint(
        painter: YaldaSkyPainter(mirrored: !rtl),
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      l10n.yaldaGreeting,
                      style: AppTypography.headlineMd.copyWith(
                        color: YaldaColors.onSky,
                      ),
                    ),
                    SizedBox(height: tokens.spaceXs),
                    Text(
                      l10n.yaldaSubtitle,
                      style: AppTypography.bodySm.copyWith(
                        color: YaldaColors.onSkyMuted,
                      ),
                    ),
                    if (onFal != null) ...[
                      SizedBox(height: tokens.spaceSm),
                      FilledButton.icon(
                        key: const Key('yalda-fal'),
                        style: FilledButton.styleFrom(
                          backgroundColor: const Color(0xFFA0F0C8),
                          foregroundColor: const Color(0xFF0E3B28),
                          shape: const StadiumBorder(),
                        ),
                        onPressed: onFal,
                        icon: const Icon(Icons.menu_book_outlined),
                        label: Text(l10n.falYaldaButton),
                      ),
                    ],
                  ],
                ),
              ),
              SizedBox(width: tokens.spaceSm),
              const YaldaFruit(height: 72),
            ],
          ),
        ),
      ),
    );
  }
}
