import 'dart:convert';
import 'dart:ui' as ui;
import 'dart:ui' show Offset, Rect, Size;

import 'package:dongino/api/api_error.dart';
import 'package:dongino/features/profile/avatar_crop_geometry.dart';
import 'package:dongino/features/profile/avatar_image.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';

const _landscape = Size(400, 200);
const _portrait = Size(200, 400);

Rect _square(double left, double top, double side) =>
    Rect.fromLTWH(left, top, side, side);

/// A grey 16x8 JPEG whose EXIF data says "turn a quarter clockwise".
Uint8List _rotatedJpeg() => Uint8List.fromList([
  0xFF, 0xD8, // start of image
  // APP1: "Exif", a big-endian TIFF with the one tag Orientation = 6.
  0xFF, 0xE1, 0x00, 0x22, ...ascii.encode('Exif'), 0, 0,
  0x4D, 0x4D, 0x00, 0x2A, 0, 0, 0, 8,
  0x00, 0x01,
  0x01, 0x12, 0x00, 0x03, 0, 0, 0, 1, 0x00, 0x06, 0, 0,
  0, 0, 0, 0,
  // Quantisation table 0: all ones.
  0xFF, 0xDB, 0x00, 0x43, 0x00, ...List.filled(64, 1),
  // Baseline frame: height 8, width 16, one component.
  0xFF, 0xC0, 0x00, 0x0B, 8, 0, 8, 0, 16, 1, 1, 0x11, 0,
  // Huffman tables (DC, AC): the single code "0" means zero / end of block.
  0xFF, 0xC4, 0x00, 0x14, 0x00, 1, ...List.filled(15, 0), 0,
  0xFF, 0xC4, 0x00, 0x14, 0x10, 1, ...List.filled(15, 0), 0,
  // Scan: two empty blocks, padded with ones.
  0xFF, 0xDA, 0x00, 0x08, 1, 1, 0x00, 0, 63, 0, 0x0F,
  0xFF, 0xD9, // end of image
]);

/// Red left half, blue right half.
Future<ui.Image> _twoColours(int width, int height) async {
  final recorder = ui.PictureRecorder();
  final half = width / 2;
  ui.Canvas(recorder)
    ..drawRect(
      Rect.fromLTWH(0, 0, half, height.toDouble()),
      ui.Paint()..color = const ui.Color(0xFFFF0000),
    )
    ..drawRect(
      Rect.fromLTWH(half, 0, half, height.toDouble()),
      ui.Paint()..color = const ui.Color(0xFF0000FF),
    );
  final picture = recorder.endRecording();
  final image = await picture.toImage(width, height);
  picture.dispose();
  return image;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('geometry', () {
    test('starts with the middle square', () {
      expect(
        cropSourceRect(_landscape, initialCropView(_landscape)),
        _square(100, 0, 200),
      );
      expect(
        cropSourceRect(_portrait, initialCropView(_portrait)),
        _square(0, 100, 200),
      );
    });

    test('the window never leaves the picture', () {
      for (final (center, left) in [
        (const Offset(-500, -500), 0.0),
        (const Offset(900, 900), 200.0),
      ]) {
        expect(
          cropSourceRect(_landscape, CropView(center: center)),
          _square(left, 0, 200),
        );
      }
    });

    test('zoom is limited at both ends', () {
      expect(maxCropZoom(const Size(4000, 3000)), kMaxCropZoom);
      expect(maxCropZoom(_landscape), 200 / kMinCropSide);
      expect(maxCropZoom(const Size(1, 1)), 1);
      CropView at(double zoom) => clampCropView(
        _landscape,
        CropView(center: const Offset(200, 100), zoom: zoom),
      );
      expect(at(0.2).zoom, 1);
      expect(at(100).zoom, maxCropZoom(_landscape));
      expect(
        cropSourceRect(_landscape, at(100)).width,
        kMinCropSide,
      );
    });

    test('a drag moves the picture with the finger', () {
      // A 100 wide window shows 200 source pixels: 1 view = 2 source.
      final view = moveCropView(
        _landscape,
        start: initialCropView(_landscape),
        startFocal: Offset.zero,
        focal: const Offset(20, 30),
        scale: 1,
        window: 100,
      );
      expect(cropSourceRect(_landscape, view), _square(60, 0, 200));
    });

    test('a pinch keeps the point under the fingers', () {
      final view = moveCropView(
        _landscape,
        start: initialCropView(_landscape),
        startFocal: const Offset(25, 0),
        focal: const Offset(25, 0),
        scale: 2,
        window: 100,
      );
      // Source x 250 was a quarter window right of the middle, and still is.
      expect(view.center, const Offset(225, 100));
      expect(cropSourceRect(_landscape, view), _square(175, 50, 100));
    });

    test('rounding stays inside odd-sized pictures', () {
      for (final size in const [Size(101, 77), Size(77, 101), Size(1, 3)]) {
        for (final zoom in [1.0, 1.003, 1.1, 7.9]) {
          for (final center in [
            Offset.zero,
            Offset(size.width, size.height),
            Offset(size.width / 2 + 0.5, size.height / 3),
          ]) {
            final rect = cropSourceRect(
              size,
              CropView(center: center, zoom: zoom),
            );
            expect(rect.width, rect.height);
            expect(rect.width, greaterThanOrEqualTo(1));
            expect(rect.left, greaterThanOrEqualTo(0));
            expect(rect.top, greaterThanOrEqualTo(0));
            expect(rect.right, lessThanOrEqualTo(size.width));
            expect(rect.bottom, lessThanOrEqualTo(size.height));
            for (final edge in [rect.left, rect.top, rect.width]) {
              expect(edge, edge.roundToDouble());
            }
          }
        }
      }
    });
  });

  group('image', () {
    test('decoding applies the EXIF orientation, also downscaled', () async {
      final image = await decodeAvatar(_rotatedJpeg());
      expect((image.width, image.height), (8, 16));
      image.dispose();
      final small = await decodeAvatar(_rotatedJpeg(), maxSide: 8);
      expect((small.width, small.height), (4, 8));
      small.dispose();
    });

    test('unreadable bytes are an unsupported image', () async {
      await expectLater(
        decodeAvatar(Uint8List.fromList([1, 2, 3])),
        throwsA(isA<ApiException>()),
      );
    });

    test('the result is the chosen square as a PNG', () async {
      final source = await _twoColours(40, 20);
      final bytes = await renderAvatar(source, _square(20, 0, 20));
      source.dispose();
      expect(bytes.sublist(1, 4), ascii.encode('PNG'));
      final result = await decodeAvatar(bytes);
      expect((result.width, result.height), (20, 20));
      final pixels = (await result.toByteData())!;
      expect(pixels.getUint32(0), 0x0000FFFF); // RGBA: blue
      result.dispose();
    });

    test('a large square is scaled to what the server keeps', () async {
      final source = await _twoColours(1200, 900);
      final bytes = await renderAvatar(source, _square(0, 0, 900));
      source.dispose();
      final result = await decodeAvatar(bytes);
      expect(result.width, kAvatarOutputSide);
      expect(result.height, kAvatarOutputSide);
      result.dispose();
    });

    test('nothing of the metadata of the original is carried over', () async {
      final source = await decodeAvatar(_rotatedJpeg());
      final bytes = await renderAvatar(source, _square(0, 0, 8));
      source.dispose();
      final text = latin1.decode(bytes);
      for (final marker in ['Exif', 'eXIf', 'tEXt', 'iTXt', 'zTXt']) {
        expect(text.contains(marker), isFalse, reason: marker);
      }
    });
  });
}
