/// What the expense screens need from the device, behind providers so that
/// tests can replace them.
library;

import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';
import 'package:uuid/uuid.dart';

import '../api/api_error.dart';
import '../api/expenses_api.dart';
import '../auth/auth_providers.dart';
import '../files/picture_cache.dart';
import '../features/profile/platform_services.dart';

/// The server's upload limit (`too_large` above it).
const int kMaxReceiptBytes = 5 * 1024 * 1024;

/// The longer side of an uploaded receipt, in pixels.
const int kMaxReceiptSide = 2048;

final expensesApiProvider = Provider<ExpensesApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return ExpensesApi(ref.watch(dioProvider));
});

/// A random id for a new expense, made once per form.
final newExpenseIdProvider = Provider<String Function()>(
  (ref) => const Uuid().v4,
);

/// How a presigned receipt URL becomes an image. It is kept in the app's
/// private cache until the session ends.
final receiptImageProvider =
    Provider<ImageProvider<Object> Function(String url)>(
      (ref) => ref.watch(pictureCacheProvider).image,
    );

/// Gets a picked photo ready for upload.
typedef PrepareReceipt = Future<Uint8List> Function(XFile photo);

/// Reads the photo into memory. The picker has already downscaled it; one
/// that is still too large is scaled again here, in memory. Throws
/// [ApiException] `too_large` or `unsupported_image`.
final prepareReceiptProvider = Provider<PrepareReceipt>((ref) {
  return (photo) async => shrinkReceipt(await photo.readAsBytes());
});

/// [bytes] unchanged when they are within both limits. Otherwise a PNG (the
/// only format the engine writes) at the largest of a few sizes that fits.
Future<Uint8List> shrinkReceipt(
  Uint8List bytes, {
  int maxBytes = kMaxReceiptBytes,
  int maxSide = kMaxReceiptSide,
}) async {
  try {
    final buffer = await ui.ImmutableBuffer.fromUint8List(bytes);
    final descriptor = await ui.ImageDescriptor.encoded(buffer);
    try {
      final longer = descriptor.width > descriptor.height
          ? descriptor.width
          : descriptor.height;
      if (bytes.length <= maxBytes && longer <= maxSide) return bytes;
      final landscape = descriptor.width >= descriptor.height;
      for (final limit in [maxSide, maxSide * 3 ~/ 4, maxSide ~/ 2]) {
        final side = longer < limit ? longer : limit;
        final codec = await descriptor.instantiateCodec(
          targetWidth: landscape ? side : null,
          targetHeight: landscape ? null : side,
        );
        final frame = await codec.getNextFrame();
        final data = await frame.image.toByteData(
          format: ui.ImageByteFormat.png,
        );
        frame.image.dispose();
        codec.dispose();
        if (data != null && data.lengthInBytes <= maxBytes) {
          return data.buffer.asUint8List(
            data.offsetInBytes,
            data.lengthInBytes,
          );
        }
      }
      throw const ApiException(ApiErrorCode.tooLarge);
    } finally {
      descriptor.dispose();
      buffer.dispose();
    }
  } on ApiException {
    rethrow;
  } on Exception {
    // The engine cannot read it; the error is not shown or logged.
    throw const ApiException(ApiErrorCode.unsupportedImage);
  }
}

final RegExp _uuidName = RegExp(
  r'^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$',
);

String _baseName(String path) {
  final name = path.substring(path.lastIndexOf('/') + 1);
  final dot = name.lastIndexOf('.');
  return dot < 0 ? name : name.substring(0, dot);
}

/// Deletes the picked file. For a gallery photo the Android picker first
/// copies the original into a folder named by a random UUID next to the
/// `scaled_` file it returns; that copy, and only it, is deleted too.
Future<void> deletePickedFiles(String path) async {
  if (path.isEmpty) return;
  final file = File(path);
  try {
    if (await file.exists()) await file.delete();
    final name = _baseName(path);
    if (!name.startsWith('scaled_')) return;
    final original = name.substring('scaled_'.length);
    await for (final entry in file.parent.list(followLinks: false)) {
      if (entry is! Directory) continue;
      final folder = entry.path.substring(entry.path.lastIndexOf('/') + 1);
      if (!_uuidName.hasMatch(folder)) continue;
      var emptied = false;
      await for (final copy in entry.list(followLinks: false)) {
        if (copy is File && _baseName(copy.path) == original) {
          await copy.delete();
          emptied = true;
        }
      }
      if (emptied && await entry.list().isEmpty) await entry.delete();
    }
  } on FileSystemException {
    // Already gone; the system clears the cache eventually.
  }
}

final discardReceiptFilesProvider = Provider<DiscardPhoto>(
  (ref) => (photo) => deletePickedFiles(photo.path),
);

/// Forgets every decoded image, receipts included.
void clearImageMemory() {
  PaintingBinding.instance.imageCache
    ..clear()
    ..clearLiveImages();
}
