import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:dongino/push/builtin_store.dart';
import 'package:dongino/push/instant_listener.dart';
import 'package:dongino/push/instant_main.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';

const _topic = 'upAAAAAAAAAAAA';
const _other = 'upBBBBBBBBBBBB';

class _Socket implements InstantSocket {
  final controller = StreamController<Object?>();
  bool closed = false;

  @override
  Stream<Object?> get frames => controller.stream;

  @override
  Future<void> close() async => closed = true;

  void send(String event, {String topic = _topic}) =>
      controller.add(jsonEncode({'event': event, 'topic': topic}));
}

class _Random implements Random {
  double value = 0;

  @override
  double nextDouble() => value;

  @override
  bool nextBool() => throw UnimplementedError();

  @override
  int nextInt(int max) => throw UnimplementedError();
}

class _BrokenStore extends BuiltInPushStore {
  _BrokenStore(super.kv);

  bool broken = false;

  @override
  Future<bool> readInstant() {
    if (broken) throw Exception('locked');
    return super.readInstant();
  }
}

/// A listener on the fake clock of a widget test.
class _Harness {
  _Harness(this.tester);

  final WidgetTester tester;
  final store = _BrokenStore(MemoryKeyValueStore());
  final random = _Random();
  final urls = <Uri>[];
  final sockets = <_Socket>[];
  int polls = 0;
  bool done = false;
  late InstantListener listener;

  /// Replaced to make connecting fail or hang.
  late Future<InstantSocket> Function() connect = () async {
    final socket = _Socket();
    sockets.add(socket);
    return socket;
  };

  Future<void> start() async {
    await store.write(_subscription(_topic));
    await store.writeInstant(true);
    listener = InstantListener(
      store,
      () async => polls++,
      connect: (url) {
        urls.add(url);
        return connect();
      },
      now: tester.binding.clock.now,
      random: random,
    );
    unawaited(listener.run().then((_) => done = true));
    await settle();
  }

  _Socket get socket => sockets.last;

  Future<void> settle() => tester.pump();

  Future<void> wait(Duration time) async {
    await tester.pump(time);
    await tester.pump();
  }

  Future<void> send(String event, {String topic = _topic}) async {
    socket.send(event, topic: topic);
    await settle();
    await settle();
  }

  /// Ends the run, so that no timer outlives the test.
  Future<void> stop() async {
    await store.writeInstant(false);
    store.broken = false;
    if (sockets.isNotEmpty && !socket.closed) {
      socket.send('keepalive');
      await settle();
      await settle();
    }
    for (var i = 0; i < 4 && !done; i++) {
      await wait(const Duration(minutes: 11));
    }
    expect(done, isTrue);
  }
}

BuiltInSubscription _subscription(String topic) => BuiltInSubscription(
  origin: 'https://push.example.org',
  topic: topic,
  keys: 'unused',
);

const _second = Duration(seconds: 1);

void main() {
  testWidgets('connects to the WebSocket of the topic', (tester) async {
    final h = _Harness(tester);
    await h.start();
    expect(h.urls.map((u) => '$u'), ['wss://push.example.org/$_topic/ws']);
    await h.stop();
  });

  testWidgets('open and message poll, a keepalive does not', (tester) async {
    final h = _Harness(tester);
    await h.start();
    expect(h.polls, 0);
    await h.send('open');
    expect(h.polls, 1);
    await h.send('keepalive');
    expect(h.polls, 1);
    await h.send('message');
    expect(h.polls, 2);
    await h.stop();
  });

  testWidgets('other topics and unusable frames are ignored', (tester) async {
    final h = _Harness(tester);
    await h.start();
    await h.send('message', topic: _other);
    for (final frame in <Object>[
      'not json',
      '[]',
      '{"event":"message"}',
      utf8.encode('{"event":"message","topic":"$_topic"}'),
      jsonEncode({'event': 'message', 'topic': _topic, 'x': 'a' * 17000}),
      // Short in characters, too long in bytes.
      jsonEncode({'event': 'message', 'topic': _topic, 'x': 'ی' * 9000}),
    ]) {
      h.socket.controller.add(frame);
      await h.settle();
    }
    expect(h.polls, 0);
    expect(h.socket.closed, isFalse);
    await h.stop();
  });

  testWidgets('the delay doubles up to ten minutes', (tester) async {
    final h = _Harness(tester);
    h.connect = () async => throw Exception('offline');
    await h.start();
    var attempts = 1;
    for (final seconds in [5, 10, 20, 40, 80, 160, 320, 600, 600]) {
      await h.wait(Duration(seconds: seconds) - _second);
      expect(h.urls, hasLength(attempts), reason: 'before $seconds s');
      await h.wait(_second);
      expect(h.urls, hasLength(++attempts), reason: 'after $seconds s');
    }
    await h.stop();
  });

  testWidgets('jitter takes up to a fifth off the delay', (tester) async {
    final h = _Harness(tester);
    h.random.value = 0.999999;
    h.connect = () async => throw Exception('offline');
    await h.start();
    // The first delay would be 4 s, but connects are 5 s apart at least.
    await h.wait(const Duration(milliseconds: 4100));
    expect(h.urls, hasLength(1));
    await h.wait(const Duration(milliseconds: 900));
    expect(h.urls, hasLength(2));
    // The second is 10 s less a fifth.
    await h.wait(const Duration(milliseconds: 7900));
    expect(h.urls, hasLength(2));
    await h.wait(const Duration(milliseconds: 200));
    expect(h.urls, hasLength(3));
    await h.stop();
  });

  group('the network is back', () {
    testWidgets('a backoff wait ends and the delay starts over', (
      tester,
    ) async {
      final h = _Harness(tester);
      h.connect = () async => throw Exception('offline');
      await h.start();
      for (final seconds in [5, 10, 20, 40, 80, 160, 320]) {
        await h.wait(_second * seconds);
      }
      expect(h.urls, hasLength(8));
      // Ten minutes would follow.
      await h.wait(_second * 30);
      expect(h.urls, hasLength(8));
      h.listener.retryNow();
      await h.settle();
      await h.settle();
      expect(h.urls, hasLength(9));
      await h.wait(_second * 4);
      expect(h.urls, hasLength(9));
      await h.wait(_second);
      expect(h.urls, hasLength(10));
      await h.stop();
    });

    testWidgets('a connection that was just heard is kept', (tester) async {
      final h = _Harness(tester);
      await h.start();
      h.listener.retryNow();
      await h.settle();
      await h.wait(_second * 60);
      h.listener.retryNow();
      await h.settle();
      await h.settle();
      expect(h.socket.closed, isFalse);
      await h.wait(_second * 50);
      await h.send('keepalive');
      await h.wait(_second * 50);
      h.listener.retryNow();
      await h.settle();
      await h.settle();
      expect(h.sockets, hasLength(1));
      expect(h.socket.closed, isFalse);
      await h.stop();
    });

    testWidgets('a connection silent for over a minute is replaced', (
      tester,
    ) async {
      final h = _Harness(tester);
      await h.start();
      final first = h.socket;
      await h.wait(_second * 61);
      expect(first.closed, isFalse);
      h.listener.retryNow();
      await h.settle();
      await h.settle();
      expect(first.closed, isTrue);
      expect(h.sockets, hasLength(2));
      await h.stop();
    });

    testWidgets('a flapping network connects at most every 5 seconds', (
      tester,
    ) async {
      final h = _Harness(tester);
      final times = <DateTime>[];
      h.connect = () async {
        times.add(tester.binding.clock.now());
        throw Exception('offline');
      };
      await h.start();
      for (var i = 0; i < 120; i++) {
        h.listener.retryNow();
        await h.wait(const Duration(milliseconds: 500));
      }
      expect(times.length, inInclusiveRange(10, 13));
      for (var i = 1; i < times.length; i++) {
        expect(
          times[i].difference(times[i - 1]),
          greaterThanOrEqualTo(_second * 5),
        );
      }
      await h.stop();
    });

    testWidgets('the service says so over the channel', (tester) async {
      var calls = 0;
      listenToService(() => calls++);
      const codec = StandardMethodCodec();
      for (final method in ['other', 'network']) {
        await tester.binding.defaultBinaryMessenger.handlePlatformMessage(
          'dongino/instant_push_service',
          codec.encodeMethodCall(MethodCall(method)),
          (_) {},
        );
      }
      expect(calls, 1);
    });
  });

  testWidgets('a short connection does not reset the delay', (tester) async {
    final h = _Harness(tester);
    await h.start();
    await h.socket.controller.close();
    await h.settle();
    await h.wait(_second * 5);
    expect(h.sockets, hasLength(2));
    await h.wait(_second * 119);
    await h.socket.controller.close();
    await h.settle();
    await h.wait(_second * 9);
    expect(h.sockets, hasLength(2));
    await h.wait(_second);
    expect(h.sockets, hasLength(3));
    await h.stop();
  });

  testWidgets('a connection that lived two minutes resets it', (tester) async {
    final h = _Harness(tester);
    await h.start();
    for (var i = 0; i < 3; i++) {
      await h.socket.controller.close();
      await h.settle();
      await h.wait(_second * (5 << i));
    }
    expect(h.sockets, hasLength(4));
    await h.wait(const Duration(minutes: 2));
    await h.socket.controller.close();
    await h.settle();
    await h.wait(_second * 5);
    expect(h.sockets, hasLength(5));
    await h.stop();
  });

  testWidgets('an error reconnects', (tester) async {
    final h = _Harness(tester);
    await h.start();
    final first = h.socket;
    first.controller.addError(Exception('reset'));
    await h.settle();
    await h.settle();
    expect(first.closed, isTrue);
    await h.wait(_second * 5);
    expect(h.sockets, hasLength(2));
    await h.stop();
  });

  testWidgets('no frame for three minutes: closed and reconnected', (
    tester,
  ) async {
    final h = _Harness(tester);
    await h.start();
    final first = h.socket;
    await h.wait(_second * 170);
    await h.send('keepalive');
    await h.wait(_second * 170);
    expect(first.closed, isFalse);
    // A frame that is not ours is no sign of life.
    await h.send('keepalive', topic: _other);
    await h.wait(_second * 11);
    expect(first.closed, isTrue);
    await h.wait(_second * 5);
    expect(h.sockets, hasLength(2));
    await h.stop();
  });

  testWidgets('connecting is given up after 15 seconds', (tester) async {
    final h = _Harness(tester);
    final late = Completer<InstantSocket>();
    h.connect = () => h.urls.length == 1
        ? late.future
        : Future.error(Exception('offline'));
    await h.start();
    await h.wait(_second * 15);
    await h.wait(_second * 5);
    expect(h.urls, hasLength(2));
    final socket = _Socket();
    late.complete(socket);
    await h.settle();
    await h.settle();
    expect(socket.closed, isTrue);
    await h.stop();
  });

  testWidgets('stops when the subscription is wiped', (tester) async {
    final h = _Harness(tester);
    await h.start();
    await h.store.wipe();
    await h.send('keepalive');
    expect(h.done, isTrue);
    expect(h.socket.closed, isTrue);
  });

  testWidgets('stops when the topic changed', (tester) async {
    final h = _Harness(tester);
    await h.start();
    await h.store.write(_subscription(_other));
    await h.send('keepalive');
    expect(h.done, isTrue);
    expect(h.socket.closed, isTrue);
    expect(h.sockets, hasLength(1));
  });

  testWidgets('a topic that changed between connections is not joined', (
    tester,
  ) async {
    final h = _Harness(tester);
    await h.start();
    await h.socket.controller.close();
    await h.settle();
    await h.store.write(_subscription(_other));
    await h.wait(_second * 5);
    expect(h.done, isTrue);
    expect(h.urls, hasLength(1));
  });

  testWidgets('stops when instant mode is switched off', (tester) async {
    final h = _Harness(tester);
    await h.start();
    await h.store.writeInstant(false);
    await h.send('keepalive');
    expect(h.done, isTrue);
    expect(h.socket.closed, isTrue);
  });

  testWidgets('without the flag nothing is connected', (tester) async {
    final store = BuiltInPushStore(MemoryKeyValueStore());
    await store.write(_subscription(_topic));
    var connects = 0;
    await InstantListener(
      store,
      () async {},
      connect: (url) async {
        connects++;
        return _Socket();
      },
    ).run();
    expect(connects, 0);
  });

  testWidgets('unreadable storage is waited out', (tester) async {
    final h = _Harness(tester);
    await h.start();
    h.store.broken = true;
    // A frame that cannot be checked ends nothing.
    await h.send('keepalive');
    expect(h.socket.closed, isFalse);
    await h.socket.controller.close();
    await h.settle();
    await h.wait(_second * 5);
    expect(h.sockets, hasLength(1));
    expect(h.done, isFalse);
    h.store.broken = false;
    await h.wait(_second * 10);
    expect(h.sockets, hasLength(2));
    expect(tester.takeException(), isNull);
    await h.stop();
  });
}
