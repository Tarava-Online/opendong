import 'dart:io';
import 'dart:typed_data';

import 'package:dongino/files/photo_store.dart';
import 'package:dongino/files/picture_cache.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

const _version = '0123456789abcdef0123456789abcdef';
String _url(String token, [String version = _version]) =>
    'https://api.example.org/v1/media/$token?v=$version';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory root;
  setUp(() => root = Directory.systemTemp.createTempSync('pictures'));
  tearDown(() => root.deleteSync(recursive: true));

  test('a picture is known by what the server says, not by its token', () {
    expect(pictureKey(_url('a')), _version);
    expect(pictureKey(_url('b')), _version);
    // A server before 0.11.1, and a value that is not one.
    expect(pictureKey('https://api.example.org/v1/media/a'), isNull);
    expect(pictureKey(_url('a', '../x')), isNull);
    expect(
      pictureKey('https://s3.example.org/b/covers/1.jpg?X-Amz-Signature=1'),
      pictureKey('https://s3.example.org/b/covers/1.jpg?X-Amz-Signature=2'),
    );
    expect(pictureKey('https://example.org/a.jpg'), isNull);
  });

  group('cache', () {
    late List<String> fetched;
    late Directory folder;
    PictureCache cache() => PictureCache(() async => folder, (url) async {
      fetched.add(url);
      if (url.contains('gone')) throw const HttpException('404');
      return Uint8List.fromList([1, 2, 3]);
    });
    setUp(() {
      fetched = [];
      folder = Directory('${root.path}/pictures');
    });

    test('loads once, also for a new URL and after a restart', () async {
      final first = cache();
      await Future.wait([
        first.load(_version, _url('a')),
        first.load(_version, _url('b')),
      ]);
      expect(fetched, [_url('a')]);
      expect(await cache().load(_version, _url('c')), [1, 2, 3]);
      expect(fetched, hasLength(1));
      expect(first.image(_url('a')), first.image(_url('b')));
      expect(first.image('https://example.org/a.jpg'), isA<NetworkImage>());
    });

    test('a failure is not kept', () async {
      final pictures = cache();
      await expectLater(
        pictures.load(_version, _url('gone')),
        throwsA(isA<HttpException>()),
      );
      expect(await pictures.load(_version, _url('a')), [1, 2, 3]);
    });

    test(
      'nothing is left after the session, not even what was on its way',
      () async {
        final pictures = cache();
        await pictures.load(_version, _url('a'));
        final late = pictures.load('f' * 32, _url('b', 'f' * 32));
        await pictures.clear();
        await late;
        expect(
          folder.existsSync() ? folder.listSync() : const <FileSystemEntity>[],
          isEmpty,
        );
      },
    );
  });

  group('photos of the app', () {
    test('are kept per event and go with the session', () async {
      final store = PhotoStore(() async => Directory('${root.path}/photos'));
      final source = File('${root.path}/download')..writeAsBytesSync([7]);
      final path = await store.keep('e1', 'f1', source.path);

      expect(File(path!).readAsBytesSync(), [7]);
      expect(source.existsSync(), isFalse);
      expect(await store.all('e1'), {'f1': path});
      expect(await store.all('e2'), isEmpty);
      await store.remove('e1', 'f1');
      expect(await store.all('e1'), isEmpty);
      await store.clear();
      expect(Directory('${root.path}/photos').existsSync(), isFalse);
    });

    test('an id that is not plain is no path', () async {
      final store = PhotoStore(() async => Directory('${root.path}/photos'));
      final source = File('${root.path}/download')..writeAsBytesSync([7]);
      expect(await store.keep('e1', '../f1', source.path), isNull);
      expect(await store.keep('../e1', 'f1', source.path), isNull);
      expect(source.existsSync(), isTrue);
    });
  });
}
