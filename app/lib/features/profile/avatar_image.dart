/// Decoding the picked photo and encoding its cropped square, both in memory
/// and behind providers so that widget tests can replace them.
library;

import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';

/// The longer side of the decoded photo, in pixels: bounds the memory used.
const int kAvatarDecodeSide = 2048;

/// The largest side of an uploaded avatar: what the server keeps. A PNG of this
/// size is always far below the upload limit.
const int kAvatarOutputSide = 512;

/// Decodes a photo, upright and downscaled. The caller disposes the image.
typedef DecodeAvatar = Future<ui.Image> Function(Uint8List bytes);

/// Encodes the square [source] of [image] as the file to upload.
typedef RenderAvatar =
    Future<Uint8List> Function(ui.Image image, ui.Rect source);

final decodeAvatarProvider = Provider<DecodeAvatar>((ref) => decodeAvatar);

final renderAvatarProvider = Provider<RenderAvatar>((ref) => renderAvatar);

/// The engine applies the EXIF orientation while decoding, so the pixels of the
/// result are upright. Throws [ApiException] `unsupported_image`.
Future<ui.Image> decodeAvatar(
  Uint8List bytes, {
  int maxSide = kAvatarDecodeSide,
}) async {
  try {
    final buffer = await ui.ImmutableBuffer.fromUint8List(bytes);
    try {
      final descriptor = await ui.ImageDescriptor.encoded(buffer);
      try {
        final landscape = descriptor.width >= descriptor.height;
        final longer = math.max(descriptor.width, descriptor.height);
        final shrink = longer > maxSide;
        final codec = await descriptor.instantiateCodec(
          targetWidth: shrink && landscape ? maxSide : null,
          targetHeight: shrink && !landscape ? maxSide : null,
        );
        try {
          return (await codec.getNextFrame()).image;
        } finally {
          codec.dispose();
        }
      } finally {
        descriptor.dispose();
      }
    } finally {
      buffer.dispose();
    }
  } on Exception {
    // The engine cannot read it; the error is not shown or logged.
    throw const ApiException(ApiErrorCode.unsupportedImage);
  }
}

/// A new PNG (the only format the engine writes) drawn from the pixels alone,
/// so nothing of the original file's metadata is carried over. [image] is only
/// used before the first `await`.
Future<Uint8List> renderAvatar(ui.Image image, ui.Rect source) async {
  final side = math.max(1, math.min(source.width.round(), kAvatarOutputSide));
  final recorder = ui.PictureRecorder();
  ui.Canvas(recorder).drawImageRect(
    image,
    source,
    ui.Rect.fromLTWH(0, 0, side.toDouble(), side.toDouble()),
    ui.Paint()..filterQuality = ui.FilterQuality.medium,
  );
  final picture = recorder.endRecording();
  final ui.Image square;
  try {
    square = await picture.toImage(side, side);
  } finally {
    picture.dispose();
  }
  try {
    final data = await square.toByteData(format: ui.ImageByteFormat.png);
    if (data == null) {
      throw const ApiException(ApiErrorCode.unsupportedImage);
    }
    return data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes);
  } finally {
    square.dispose();
  }
}
