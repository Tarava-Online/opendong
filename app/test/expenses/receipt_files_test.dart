import 'dart:io';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:dongino/api/api_error.dart';
import 'package:dongino/expenses/receipt_services.dart';
import 'package:flutter/painting.dart';
import 'package:flutter_test/flutter_test.dart';

Future<Uint8List> _png(int width, int height) async {
  final recorder = ui.PictureRecorder();
  Canvas(recorder).drawColor(const Color(0xFF336699), BlendMode.src);
  final image = await recorder.endRecording().toImage(width, height);
  final data = await image.toByteData(format: ui.ImageByteFormat.png);
  image.dispose();
  return data!.buffer.asUint8List();
}

Future<(int, int)> _size(Uint8List bytes) async {
  final buffer = await ui.ImmutableBuffer.fromUint8List(bytes);
  final descriptor = await ui.ImageDescriptor.encoded(buffer);
  return (descriptor.width, descriptor.height);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('shrinkReceipt', () {
    test('leaves a photo within the limits as it is', () async {
      final bytes = await _png(200, 100);
      expect(identical(await shrinkReceipt(bytes), bytes), isTrue);
    });

    test('scales the longer side down to 2048 pixels', () async {
      expect(
        await _size(await shrinkReceipt(await _png(3000, 1500))),
        (2048, 1024),
      );
      expect(
        await _size(await shrinkReceipt(await _png(1500, 3000))),
        (1024, 2048),
      );
    });

    test('refuses what cannot be made small enough', () async {
      await expectLater(
        shrinkReceipt(await _png(100, 100), maxBytes: 10),
        throwsA(
          isA<ApiException>().having(
            (e) => e.code,
            'code',
            ApiErrorCode.tooLarge,
          ),
        ),
      );
    });

    test('refuses what is not an image', () async {
      await expectLater(
        shrinkReceipt(Uint8List.fromList([1, 2, 3])),
        throwsA(
          isA<ApiException>().having(
            (e) => e.code,
            'code',
            ApiErrorCode.unsupportedImage,
          ),
        ),
      );
    });
  });

  group('deletePickedFiles', () {
    late Directory cache;
    setUp(() => cache = Directory.systemTemp.createTempSync('picker'));
    tearDown(() => cache.deleteSync(recursive: true));

    File make(String path) =>
        File('${cache.path}/$path')..createSync(recursive: true);

    const uuid = '1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed';

    test('deletes the scaled file and the gallery copy behind it', () async {
      final scaled = make('scaled_IMG_1.jpg');
      final original = make('$uuid/IMG_1.png');
      final unrelated = make('tiles/IMG_1.png');
      final otherPhoto = make('2b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed/IMG_2.jpg');

      await deletePickedFiles(scaled.path);

      expect(scaled.existsSync(), isFalse);
      expect(original.existsSync(), isFalse);
      expect(original.parent.existsSync(), isFalse);
      expect(unrelated.existsSync(), isTrue);
      expect(otherPhoto.existsSync(), isTrue);
    });

    test('a file that was not scaled takes nothing else with it', () async {
      final photo = make('IMG_1.jpg');
      final other = make('$uuid/IMG_1.jpg');
      await deletePickedFiles(photo.path);
      expect(photo.existsSync(), isFalse);
      expect(other.existsSync(), isTrue);
      await deletePickedFiles(photo.path);
      await deletePickedFiles('');
    });
  });
}
