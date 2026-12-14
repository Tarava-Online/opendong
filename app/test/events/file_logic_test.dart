import 'dart:convert';

import 'package:dongino/api/file_models.dart';
import 'package:dongino/files/file_name.dart';
import 'package:dongino/files/file_platform.dart';
import 'package:dongino/files/saved_files.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/files.dart';

const _pdf = 'application/pdf';

void main() {
  group('safeFileName', () {
    test('keeps the last part and takes the extension of the type', () {
      expect(safeFileName('../../a/b\\invoice.apk', _pdf), 'invoice.pdf');
      expect(safeFileName('گزارش‌کار', _pdf), 'گزارش‌کار.pdf');
    });

    test('drops hidden, reserved and direction characters', () {
      expect(safeFileName(' ..a\u202eb<c>:"|?*\u0007 .pdf. ', _pdf), 'abc.pdf');
      expect(safeFileName('...', _pdf), 'file.pdf');
      expect(safeFileName('', _pdf), 'file.pdf');
    });

    test('cuts to 100 characters and 180 bytes', () {
      expect(safeFileName('a' * 300, _pdf), '${'a' * 100}.pdf');
      final persian = safeFileName('ب' * 300, _pdf);
      expect(utf8.encode(persian).length, 180 + '.pdf'.length);
    });
  });

  test('a broken preview is no preview', () {
    final file = EventFile.fromJson(fileJson(preview: '%%%'));
    expect(file.preview, isNull);
  });

  test('saved items are remembered per account', () async {
    final kv = MemoryKeyValueStore();
    final store = SavedFilesStore(kv);
    await store.put('u1', 'f1', 'content://media/1');

    expect(await store.all('u1'), {'f1': 'content://media/1'});
    expect(await store.all('u2'), isEmpty);
    await store.remove('u1', 'f1');
    expect(await store.all('u1'), isEmpty);
  });

  test('the Android side is asked by name with every argument', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    final calls = <MethodCall>[];
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(AndroidFilePlatform.channel, (
      call,
    ) async {
      calls.add(call);
      return switch (call.method) {
        'pickPhotos' => [
          {'path': '/cache/p', 'name': 'a.jpg'},
        ],
        'save' => 'content://media/7',
        'preparePhoto' => '/cache/q',
        _ => true,
      };
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(
        AndroidFilePlatform.channel,
        null,
      ),
    );
    const platform = AndroidFilePlatform();

    expect(
      (await platform.pickPhotos(withLocation: false)).single.name,
      'a.jpg',
    );
    expect(calls.single.arguments, {'withLocation': false});
    expect(
      await platform.save(
        '/cache/x',
        name: 'x.mp3',
        mimeType: 'audio/mpeg',
        collection: SaveCollection.music,
      ),
      'content://media/7',
    );
    expect(await platform.exists('content://media/7'), isTrue);
    expect(calls[1].arguments, {
      'path': '/cache/x',
      'name': 'x.mp3',
      'mimeType': 'audio/mpeg',
      'collection': 'music',
    });
    expect(
      await platform.preparePhoto('/cache/p', removeLocation: true),
      '/cache/q',
    );
    expect(calls.last.arguments, {
      'path': '/cache/p',
      'removeLocation': true,
    });
  });
}
