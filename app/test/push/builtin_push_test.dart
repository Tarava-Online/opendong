import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dongino/api/api_models.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/push/builtin_distributor.dart';
import 'package:dongino/push/builtin_job.dart';
import 'package:dongino/push/builtin_poller.dart';
import 'package:dongino/push/builtin_store.dart';
import 'package:dongino/push/push_message.dart';
import 'package:dongino/push/push_platform.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:webpush_encryption/webpush_encryption.dart';

import '../helpers/builtin_push.dart';
import '../helpers/fakes.dart';
import '../helpers/push.dart';

Uint8List _b64(String s) => base64Url.decode(base64Url.normalize(s));

const _origin = 'https://push.example.org';

class _Listener implements PushDistributorListener {
  PushEndpointData? endpoint;
  int unregistered = 0;

  @override
  void onEndpoint(PushEndpointData endpoint) => this.endpoint = endpoint;

  @override
  void onRegistrationFailed() {}

  @override
  void onUnregistered() => unregistered++;
}

class _UndeletableStore extends MemoryKeyValueStore {
  @override
  Future<void> delete(String key) async => throw Exception('locked');
}

Future<(BuiltInFakes, BuiltInSubscription, _Listener)> _registered() async {
  final fakes = BuiltInFakes();
  final listener = _Listener();
  fakes.distributor
    ..listener = listener
    ..appServer = _origin;
  await fakes.distributor.use(builtInDistributorName);
  await fakes.distributor.register();
  return (fakes, (await fakes.store.read())!, listener);
}

void main() {
  test('decrypts the example of RFC 8291, appendix A', () async {
    final private = _b64('q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94');
    final public = _b64(
      'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcx'
      'aOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4',
    );
    // The RFC gives the raw scalar; the package wants PKCS#8.
    final pkcs8 = <int>[
      0x30, 0x81, 0x87, 0x02, 0x01, 0x00, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86,
      0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d,
      0x03, 0x01, 0x07, 0x04, 0x6d, 0x30, 0x6b, 0x02, 0x01, 0x01, 0x04, 0x20,
      ...private,
      0xa1, 0x44, 0x03, 0x42, 0x00,
      ...public,
    ];
    final keys = await WebPushKeySet.fromMap({
      'priv': pkcs8,
      'p256dh': public,
      'auth': _b64('BTBZMqHH6r4Tts7J_aSIgg'),
    });
    final message = _b64(
      'DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml'
      'mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT'
      'pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN',
    );

    final plain = await WebPush().decrypt(keys, message);

    expect(utf8.decode(plain), 'When I grow up, I want to be a watermelon');
  });

  group('registration', () {
    test('a random topic on the operator\'s server, with fresh keys', () async {
      final (fakes, subscription, listener) = await _registered();
      expect(subscription.topic, matches(r'^up[A-Za-z0-9]{12}$'));
      final endpoint = listener.endpoint!;
      expect(endpoint.url, '$_origin/${subscription.topic}?up=1');
      // base64url without padding, 65 and 16 bytes.
      expect(endpoint.p256dh, isNot(contains('=')));
      expect(_b64(endpoint.p256dh), hasLength(65));
      expect(_b64(endpoint.auth), hasLength(16));
      expect(fakes.scheduler.scheduled, isTrue);
      expect(fakes.apps.registrations, 0);
    });

    test('kept at the next start, replaced when the server moves', () async {
      final (fakes, first, listener) = await _registered();
      await fakes.distributor.register();
      expect((await fakes.store.read())!.topic, first.topic);

      fakes.distributor.appServer = 'https://other.example.org';
      await fakes.distributor.register();
      final moved = (await fakes.store.read())!;
      expect(moved.topic, isNot(first.topic));
      expect(listener.endpoint!.url, startsWith('https://other.example.org/'));
    });

    test('forgotten when the server names no own server any more', () async {
      final (fakes, _, listener) = await _registered();
      fakes.distributor.appServer = null;
      await fakes.distributor.register();
      expect(listener.unregistered, 1);
      expect(fakes.storage.data, isEmpty);
      expect(fakes.scheduler.scheduled, isFalse);
    });

    test('unregistering removes keys, cursor and job', () async {
      final (fakes, subscription, _) = await _registered();
      await fakes.store.writeCursor(
        subscription.topic,
        const PushCursor(since: 5),
      );
      await fakes.distributor.unregister();
      expect(fakes.storage.data, isEmpty);
      expect(fakes.scheduler.scheduled, isFalse);
      expect(fakes.apps.unregistrations, 1);
    });

    test('a registration under way does not survive an unregister', () async {
      final (fakes, _, _) = await _registered();
      final again = fakes.distributor.register();
      final gone = fakes.distributor.unregister();
      await Future.wait([again, gone]);
      expect(fakes.storage.data, isEmpty);
      expect(fakes.scheduler.scheduled, isFalse);
    });

    test('only an https origin is offered or read back', () async {
      final fakes = BuiltInFakes();
      for (final bad in [
        'http://push.example.org',
        'https://user@push.example.org',
        'https://push.example.org/path',
        'https://push.example.org?x=1',
        'https://push.example.org:70000',
      ]) {
        fakes.distributor.appServer = bad;
        expect(await fakes.distributor.distributors(), isEmpty, reason: bad);
      }
      await fakes.storage.write(
        BuiltInPushStore.subscriptionKey,
        jsonEncode({
          'origin': 'http://push.example.org',
          'topic': 'upAAAAAAAAAAAA',
          'keys': 'x',
        }),
      );
      expect(await fakes.store.read(), isNull);
    });

    test('an installed distributor app stays in charge', () async {
      final fakes = BuiltInFakes(
        apps: FakeDistributor()..chosen = 'io.heckel.ntfy',
      );
      fakes.distributor.appServer = _origin;
      expect(await fakes.distributor.current(), 'io.heckel.ntfy');
      await fakes.distributor.register();
      await fakes.distributor.resume();
      expect(fakes.apps.registrations, 1);
      expect(fakes.storage.data, isEmpty);
      expect(fakes.fetched, isEmpty);
      expect(fakes.scheduler.scheduled, isFalse);
    });
  });

  group('instant', () {
    Future<(BuiltInFakes, _Listener)> switchedOn() async {
      final (fakes, _, listener) = await _registered();
      await fakes.distributor.setInstant(true);
      fakes.service.calls.clear();
      return (fakes, listener);
    }

    test('off until asked for', () async {
      final (fakes, _, _) = await _registered();
      await fakes.distributor.resume();
      expect(await fakes.distributor.instant(), isFalse);
      expect(fakes.service.calls, isNot(contains('start')));
    });

    test('switching on stores the flag and starts the service', () async {
      final (fakes, _, _) = await _registered();
      await fakes.distributor.setInstant(true);
      expect(await fakes.store.readInstant(), isTrue);
      expect(await fakes.distributor.instant(), isTrue);
      expect(fakes.service.calls, ['start']);
      // The periodic job stays as the fallback.
      expect(fakes.scheduler.scheduled, isTrue);
    });

    test('switching off stops it and keeps the subscription', () async {
      final (fakes, _) = await switchedOn();
      await fakes.distributor.setInstant(false);
      expect(await fakes.distributor.instant(), isFalse);
      expect(fakes.service.calls, ['stop']);
      expect(await fakes.store.read(), isNotNull);
      expect(fakes.scheduler.scheduled, isTrue);
    });

    test('not without a subscription', () async {
      final fakes = BuiltInFakes();
      await fakes.distributor.setInstant(true);
      expect(fakes.storage.data, isEmpty);
      expect(fakes.service.calls, isEmpty);
    });

    test('started again on register and on resume', () async {
      final (fakes, _) = await switchedOn();
      await fakes.distributor.register();
      expect(fakes.service.calls, ['start']);
      await fakes.distributor.resume();
      expect(fakes.service.calls, ['start', 'start']);
    });

    test('restarted for a new topic', () async {
      final (fakes, _) = await switchedOn();
      fakes.distributor.appServer = 'https://other.example.org';
      await fakes.distributor.register();
      expect(fakes.service.calls, ['stop', 'start']);
    });

    test('stopped when the server names no own server any more', () async {
      final (fakes, listener) = await switchedOn();
      fakes.distributor.appServer = null;
      await fakes.distributor.register();
      expect(listener.unregistered, 1);
      expect(fakes.service.calls, ['stop']);
      expect(fakes.storage.data, isEmpty);
    });

    test('stopped by unregister', () async {
      final (fakes, _) = await switchedOn();
      await fakes.distributor.unregister();
      expect(fakes.service.calls, ['stop']);
      expect(fakes.storage.data, isEmpty);
    });

    test('stopped when another distributor is used', () async {
      final (fakes, _) = await switchedOn();
      await fakes.distributor.use('io.heckel.ntfy');
      expect(fakes.service.calls, ['stop']);
      expect(fakes.storage.data, isEmpty);
    });

    test('stopped also when the storage cannot be wiped', () async {
      final service = FakeInstantService();
      final distributor = CombinedDistributor(
        apps: FakeDistributor(),
        store: BuiltInPushStore(_UndeletableStore()),
        poller: BuiltInFakes().poller,
        scheduler: FakeScheduler(),
        service: service,
      );
      await expectLater(distributor.unregister(), throwsException);
      expect(service.calls, ['stop']);
    });

    test('a resume under way does not start it after an unregister', () async {
      final (fakes, _) = await switchedOn();
      final resumed = fakes.distributor.resume();
      final gone = fakes.distributor.unregister();
      await Future.wait([resumed, gone]);
      expect(fakes.service.running, isFalse);
    });

    test('the flag goes with a wipe and with the session', () async {
      final storage = MemoryKeyValueStore();
      final store = BuiltInPushStore(storage);
      await store.writeInstant(true);
      expect(storage.data.keys, [BuiltInPushStore.instantKey]);
      await store.wipe();
      expect(storage.data, isEmpty);
      await store.writeInstant(true);
      await SessionStore(storage).clearSession();
      expect(storage.data, isEmpty);
    });
  });

  group('poll', () {
    test('asks only for the own topic, from the start then onwards', () async {
      final (fakes, subscription, _) = await _registered();
      await fakes.poller.poll();
      expect(
        '${fakes.fetched.single}',
        '$_origin/${subscription.topic}/json?poll=1&since=all',
      );
      final body = await encryptFor(subscription, noticePayload);
      fakes.lines.add(ntfyLine(subscription, 'a', body, time: 4242));
      await fakes.poller.poll();
      await fakes.poller.poll();
      expect(fakes.fetched.last.queryParameters['since'], '4242');
    });

    test('one notification, the newest, and never twice', () async {
      final (fakes, subscription, _) = await _registered();
      final newer = noticePayload.replaceAll('event_finalized', 'transfer_pending');
      fakes.lines.addAll([
        ntfyLine(subscription, 'a', await encryptFor(subscription, noticePayload)),
        // The server pads the payload with spaces.
        ntfyLine(
          subscription,
          'b',
          await encryptFor(subscription, newer.padRight(256)),
        ),
      ]);
      await fakes.poller.poll();
      await fakes.poller.poll();
      expect(fakes.notifications.shown, hasLength(1));
      expect(
        PushNotice.fromPayload(fakes.notifications.shown.single)!.kind,
        PushKind.transferPending,
      );
    });

    test('the newest of each category', () async {
      final (fakes, subscription, _) = await _registered();
      var n = 0;
      Future<void> add(String kind, String id) async {
        final text = noticePayload
            .replaceAll('event_finalized', kind)
            .replaceAll('22222222-2222-2222-2222-222222222222', id);
        fakes.lines.add(
          ntfyLine(subscription, 'm${n++}', await encryptFor(subscription, text)),
        );
      }

      const older = '33333333-3333-3333-3333-333333333333';
      const newer = '44444444-4444-4444-4444-444444444444';
      await add('chat_message', older);
      await add('event_files', older);
      await add('event_finalized', older);
      await add('transfer_confirmed', newer);
      await add('chat_message', newer);
      await fakes.poller.poll();

      expect(
        {
          for (final payload in fakes.notifications.shown)
            PushNotice.fromPayload(payload)!.kind:
                PushNotice.fromPayload(payload)!.id,
        },
        {
          PushKind.chatMessage: newer,
          PushKind.eventFiles: older,
          PushKind.transferConfirmed: newer,
        },
      );
      expect(fakes.notifications.shown, hasLength(3));
    });

    test('a call during a run makes one more run after it', () async {
      final (fakes, subscription, _) = await _registered();
      final body = await encryptFor(subscription, noticePayload);
      final fetching = Completer<void>();
      final release = Completer<void>();
      fakes.duringFetch = () async {
        if (fakes.fetched.length > 1) {
          // Only the second run finds the message.
          fakes.lines.add(ntfyLine(subscription, 'late', body));
          return;
        }
        fetching.complete();
        await release.future;
      };
      final first = fakes.poller.poll();
      await fetching.future;
      final second = fakes.poller.poll();
      final third = fakes.poller.poll();
      release.complete();
      await Future.wait([first, second, third]);
      expect(fakes.fetched, hasLength(2));
      expect(fakes.notifications.shown, hasLength(1));
    });

    test('invalid and undecryptable messages are ignored', () async {
      final (fakes, subscription, _) = await _registered();
      final stranger = BuiltInSubscription(
        origin: _origin,
        topic: subscription.topic,
        keys: (await WebPushKeySet.newKeyPair()).serialize,
      );
      final good = await encryptFor(subscription, noticePayload);
      final other = jsonDecode(ntfyLine(subscription, 'o', good)) as Map;
      fakes.lines.addAll([
        'not json',
        '[]',
        '{"event":"open"}',
        jsonEncode({...other, 'topic': 'upOTHEROTHEROT'}),
        jsonEncode({...other, 'id': 'p', 'message': 'not base64 !'}),
        jsonEncode({...other, 'id': 'q', 'time': 'soon'}),
        // Plain text published by someone who knows the topic.
        jsonEncode({...other, 'id': 'r', 'message': noticePayload, 'encoding': null}),
        ntfyLine(subscription, 's', Uint8List(3)),
        ntfyLine(subscription, 't', Uint8List(5000)),
        ntfyLine(subscription, 'u', await encryptFor(stranger, noticePayload)),
        ntfyLine(subscription, 'v', await encryptFor(subscription, '{"v":2}')),
      ]);
      await fakes.poller.poll();
      expect(fakes.notifications.shown, isEmpty);
    });

    test('a failing server changes nothing and throws nothing', () async {
      final (fakes, _, _) = await _registered();
      fakes.duringFetch = () async => throw const SocketException('down');
      await fakes.poller.poll();
      expect(fakes.notifications.shown, isEmpty);
      expect(
        fakes.storage.data.keys,
        [BuiltInPushStore.subscriptionKey],
      );
    });

    test('switched off meanwhile: nothing shown, nothing written', () async {
      final (fakes, subscription, _) = await _registered();
      fakes.lines.add(
        ntfyLine(subscription, 'a', await encryptFor(subscription, noticePayload)),
      );
      fakes.duringFetch = fakes.store.wipe;
      await fakes.poller.poll();
      expect(fakes.notifications.shown, isEmpty);
      expect(fakes.storage.data, isEmpty);
    });

    test('the job ends itself without a subscription', () async {
      final fakes = BuiltInFakes();
      fakes.scheduler.scheduled = true;
      await runPushJob(
        store: fakes.store,
        poller: fakes.poller,
        scheduler: fakes.scheduler,
      );
      expect(fakes.scheduler.scheduled, isFalse);
      expect(fakes.fetched, isEmpty);
    });
  });

  group('fetch', () {
    late HttpServer server;
    late List<HttpHeaders> seen;

    setUp(() async {
      seen = [];
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) async {
        seen.add(request.headers);
        final response = request.response;
        switch (request.uri.path) {
          case '/moved':
            response.statusCode = HttpStatus.found;
            response.headers.set(HttpHeaders.locationHeader, '/ok');
          case '/big':
            for (var i = 0; i < 400; i++) {
              response.write('${'x' * 999}\n');
            }
          case '/slow':
            return;
          default:
            response.write('line\n');
        }
        await response.close().catchError((Object _) {});
      });
    });
    tearDown(() => server.close(force: true));

    Future<String> get(String path, {Duration? timeout}) => fetchPushMessages(
      Uri.parse('http://127.0.0.1:${server.port}$path'),
      accepts: (_) => true,
      timeout: timeout ?? const Duration(seconds: 5),
    );

    test('only https', () async {
      await expectLater(
        fetchPushMessages(Uri.parse('http://127.0.0.1:${server.port}/ok')),
        throwsArgumentError,
      );
      expect(seen, isEmpty);
    });

    test('carries no credentials', () async {
      expect(await get('/ok'), 'line\n');
      expect(seen.single.value(HttpHeaders.authorizationHeader), isNull);
      expect(seen.single.value(HttpHeaders.cookieHeader), isNull);
    });

    test('follows no redirect', () async {
      await expectLater(get('/moved'), throwsA(isA<HttpException>()));
      expect(seen, hasLength(1));
    });

    test('is capped, at a whole line', () async {
      final text = await get('/big');
      expect(text.length, lessThanOrEqualTo(maxPollBytes));
      expect(text, endsWith('x\n'));
      expect(text.length % 1000, 0);
    });

    test('gives up in time', () async {
      await expectLater(
        get('/slow', timeout: const Duration(milliseconds: 200)),
        throwsA(isA<Exception>()),
      );
    });
  });

  group('session', () {
    Future<MemoryKeyValueStore> filled() async => MemoryKeyValueStore({
      BuiltInPushStore.subscriptionKey: 'x',
      BuiltInPushStore.cursorKey: 'y',
    });

    test('clearSession removes the keys', () async {
      final storage = await filled();
      await SessionStore(storage).clearSession();
      expect(storage.data, isEmpty);
    });

    test('a new login removes what was left', () async {
      final storage = await filled();
      await SessionStore(storage).saveTokens(
        const TokenPair(
          accessToken: 'a',
          tokenType: 'bearer',
          expiresIn: 900,
          refreshToken: 'r',
          refreshExpiresIn: 3600,
        ),
      );
      expect(storage.data.keys, [SessionStore.refreshTokenKey]);
    });
  });
}
