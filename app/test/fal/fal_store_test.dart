import 'dart:convert';

import 'package:dongino/features/fal/fal_access.dart';
import 'package:dongino/features/fal/fal_store.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import 'fal_helpers.dart';

void main() {
  group('shown poems', () {
    test('nothing stored reads as none', () async {
      expect(await FalStore(MemoryKeyValueStore()).readShown(), isEmpty);
    });

    test('what was written is read back, in order', () async {
      final store = FalStore(MemoryKeyValueStore());
      await store.writeShown(['b', 'a', 'c']);
      expect(await store.readShown(), ['b', 'a', 'c']);
    });

    test('unreadable data reads as none', () async {
      final kv = MemoryKeyValueStore({FalStore.shownKey: 'not json {'});
      expect(await FalStore(kv).readShown(), isEmpty);
      kv.data[FalStore.shownKey] = '{"a": 1}';
      expect(await FalStore(kv).readShown(), isEmpty);
    });

    test('entries that are not text are dropped', () async {
      final kv = MemoryKeyValueStore({
        FalStore.shownKey: jsonEncode(['a', 3, null, 'b']),
      });
      expect(await FalStore(kv).readShown(), ['a', 'b']);
    });

    test('a failing store neither throws nor stops the fal', () async {
      final store = FalStore(ThrowingKeyValueStore());
      expect(await store.readShown(), isEmpty);
      await store.writeShown(['a']);
    });
  });

  group('last known access', () {
    test('nothing stored reads as null', () async {
      expect(await FalStore(MemoryKeyValueStore()).readAccess('u', 'g'), isNull);
    });

    test('open and locked are read back', () async {
      final store = FalStore(MemoryKeyValueStore());
      await store.writeAccess('u', 'g', FalAccess.locked);
      expect(await store.readAccess('u', 'g'), FalAccess.locked);
      await store.writeAccess('u', 'g', FalAccess.open);
      expect(await store.readAccess('u', 'g'), FalAccess.open);
    });

    test('another user or group gets nothing', () async {
      final store = FalStore(MemoryKeyValueStore());
      await store.writeAccess('u', 'g', FalAccess.locked);
      expect(await store.readAccess('v', 'g'), isNull);
      expect(await store.readAccess('u', 'h'), isNull);
    });

    test('unreadable data reads as null', () async {
      final kv = MemoryKeyValueStore({FalStore.accessKey: '[1, 2]'});
      expect(await FalStore(kv).readAccess('u', 'g'), isNull);
      kv.data[FalStore.accessKey] = '{"user":"u","group":"g","open":"yes"}';
      expect(await FalStore(kv).readAccess('u', 'g'), isNull);
      kv.data[FalStore.accessKey] = 'oops';
      expect(await FalStore(kv).readAccess('u', 'g'), isNull);
    });

    test('a failing store neither throws nor stops the fal', () async {
      final store = FalStore(ThrowingKeyValueStore());
      expect(await store.readAccess('u', 'g'), isNull);
      await store.writeAccess('u', 'g', FalAccess.open);
    });

    test('only ids are kept, nothing about people', () async {
      final kv = MemoryKeyValueStore();
      await FalStore(kv).writeAccess('u', 'g', FalAccess.open);
      final json = jsonDecode(kv.data[FalStore.accessKey]!) as Map;
      expect(json.keys.toSet(), {'user', 'group', 'open'});
    });
  });
}
