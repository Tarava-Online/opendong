/// The geometry of the profile photo crop: which square of the picture is
/// inside the crop window. Pure functions; sizes and points named "source" are
/// in pixels of the picture, "view" ones in logical pixels of the screen.
library;

import 'dart:math' as math;
import 'dart:ui';

/// The largest magnification over "the whole shorter side in the window".
const double kMaxCropZoom = 8;

/// Zooming stops when the window shows this many source pixels across.
const double kMinCropSide = 64;

/// What the window shows: [center] is the source point in the middle of it, and
/// [zoom] is 1 when the shorter side of the picture just fills it. Neither
/// depends on the size of the window, so a layout change keeps the selection.
class CropView {
  const CropView({required this.center, this.zoom = 1});

  final Offset center;
  final double zoom;
}

/// The middle of the picture, not magnified.
CropView initialCropView(Size image) =>
    CropView(center: Offset(image.width / 2, image.height / 2));

double maxCropZoom(Size image) =>
    (image.shortestSide / kMinCropSide).clamp(1.0, kMaxCropZoom);

/// The side of the shown square, in source pixels.
double cropSide(Size image, double zoom) => image.shortestSide / zoom;

/// [view] with the zoom in its limits and the window fully on the picture.
CropView clampCropView(Size image, CropView view) {
  final zoom = view.zoom.clamp(1.0, maxCropZoom(image));
  final half = cropSide(image, zoom) / 2;
  double inside(double value, double length) =>
      // The upper bound can fall a rounding error below the lower one.
      math.max(half, math.min(value, length - half));
  return CropView(
    center: Offset(
      inside(view.center.dx, image.width),
      inside(view.center.dy, image.height),
    ),
    zoom: zoom,
  );
}

/// The view after a drag and pinch that began at [start]. The source point that
/// was under [startFocal] stays under [focal]; both are measured from the
/// middle of the window, which is [window] logical pixels wide.
CropView moveCropView(
  Size image, {
  required CropView start,
  required Offset startFocal,
  required Offset focal,
  required double scale,
  required double window,
}) {
  final zoom = (start.zoom * scale).clamp(1.0, maxCropZoom(image));
  final anchor =
      start.center + startFocal * (cropSide(image, start.zoom) / window);
  return clampCropView(
    image,
    CropView(
      center: anchor - focal * (cropSide(image, zoom) / window),
      zoom: zoom,
    ),
  );
}

/// The square of whole source pixels to keep: never empty, never past an edge.
/// [image] has whole-number sides.
Rect cropSourceRect(Size image, CropView view) {
  final clamped = clampCropView(image, view);
  final width = image.width.round();
  final height = image.height.round();
  final side = cropSide(
    image,
    clamped.zoom,
  ).round().clamp(1, math.min(width, height));
  final left = (clamped.center.dx - side / 2).round().clamp(0, width - side);
  final top = (clamped.center.dy - side / 2).round().clamp(0, height - side);
  return Rect.fromLTWH(
    left.toDouble(),
    top.toDouble(),
    side.toDouble(),
    side.toDouble(),
  );
}
