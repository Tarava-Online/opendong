import 'dart:async';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/config/app_config.dart';
import 'package:dongino/events/event_logic.dart';
import 'package:dongino/events/map_cache.dart';
import 'package:dongino/events/place_search.dart';
import 'package:dongino/features/events/map_picker_screen.dart';
import 'package:dongino/features/events/user_location.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:latlong2/latlong.dart';

import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

/// The right-to-left override.
final _override = String.fromCharCode(0x202E);

const _tehran = LatLng(35.6892, 51.389);
const _user = LatLng(36.5, 52.5);

/// Answers when the test says so.
class _FakeLocation extends UserLocation {
  final pending = <Completer<LocationResult>>[];
  int calls = 0;
  int cancels = 0;

  @override
  Future<LocationResult> current() {
    calls++;
    final answer = Completer<LocationResult>();
    pending.add(answer);
    return answer.future;
  }

  @override
  Future<void> cancel() async => cancels++;

  Future<void> answer(WidgetTester tester, LocationResult result) async {
    pending.removeAt(0).complete(result);
    await tester.pumpAndSettle();
  }
}

Map<String, Object?> _placeJson(String name, String lat, String lon) => {
  'display_name': name,
  'lat': lat,
  'lon': lon,
};

final _found = [
  _placeJson('توچال، تهران', '35.884', '51.419'),
  _placeJson('دربند', '35.823', '51.427'),
];

class _Picker {
  _Picker({FakeHandler? geocoder, this.searchConfigured = true})
    : adapter = FakeAdapter(geocoder ?? (r) => jsonBody(200, _found));

  final FakeAdapter adapter;
  final bool searchConfigured;
  final location = _FakeLocation();

  /// What the screen popped.
  MapPoint? popped;

  Future<void> open(WidgetTester tester, {MapPoint? initial}) async {
    await pumpScreen(
      tester,
      Builder(
        builder: (context) => TextButton(
          onPressed: () async {
            popped = await Navigator.of(context).push<MapPoint>(
              MaterialPageRoute(
                builder: (_) => MapPickerScreen(initial: initial),
              ),
            );
          },
          child: const Text('open'),
        ),
      ),
      overrides: [
        userLocationProvider.overrideWithValue(location),
        mapTileCacheProvider.overrideWithValue(FakeMapTileCache()),
        if (searchConfigured)
          placeSearchDioProvider.overrideWith(
            (ref) => Dio()..httpClientAdapter = adapter,
          )
        else
          placeSearchProvider.overrideWithValue(null),
      ],
    );
    await tester.tap(find.text('open'));
    // The location answer may be pending: nothing may be waited out.
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
  }
}

MapCamera _camera(WidgetTester tester) =>
    tester.widget<FlutterMap>(find.byType(FlutterMap)).mapController!.camera;

void _expectAt(WidgetTester tester, LatLng at) {
  final center = _camera(tester).center;
  expect(center.latitude, closeTo(at.latitude, 1e-6));
  expect(center.longitude, closeTo(at.longitude, 1e-6));
}

final _field = find.byKey(const Key('place-search'));
final _pin = find.byKey(const Key('map-pin'));
final _dot = find.byKey(const Key('user-dot'));
final _use = find.widgetWithText(FilledButton, 'انتخاب این نقطه');

Future<void> _submit(WidgetTester tester, String query) async {
  await tester.enterText(_field, query);
  await tester.testTextInput.receiveAction(TextInputAction.search);
  await tester.pumpAndSettle();
}

/// A tap on the map waits out the double-tap window.
Future<void> _tapMap(WidgetTester tester) async {
  await tester.tapAt(tester.getCenter(find.byType(FlutterMap)));
  await tester.pump(const Duration(milliseconds: 600));
}

void main() {
  setUpAll(loadAppFonts);

  group('my location', () {
    testWidgets('a new point starts at the user, without a pin', (
      tester,
    ) async {
      final picker = _Picker();
      await picker.open(tester);
      expect(picker.location.calls, 1);
      _expectAt(tester, _tehran);

      await picker.location.answer(tester, const LocationFound(_user));

      _expectAt(tester, _user);
      expect(_camera(tester).zoom, 15);
      expect(_dot, findsOneWidget);
      expect(_pin, findsNothing);
      expect(
        tester.widget<FilledButton>(find.byType(FilledButton)).onPressed,
        isNull,
      );
    });

    testWidgets('an existing point is not left, and nothing is asked', (
      tester,
    ) async {
      final picker = _Picker();
      await picker.open(tester, initial: MapPoint(35.7, 51.4));
      expect(picker.location.calls, 0);
      _expectAt(tester, const LatLng(35.7, 51.4));

      await tester.tap(find.byTooltip('موقعیت من'));
      await tester.pump();
      await picker.location.answer(tester, const LocationFound(_user));
      _expectAt(tester, _user);
      expect(_dot, findsOneWidget);
    });

    testWidgets('the automatic attempt fails silently', (tester) async {
      final picker = _Picker();
      await picker.open(tester);
      await picker.location.answer(tester, const LocationDenied());
      expect(find.byType(SnackBar), findsNothing);
      _expectAt(tester, _tehran);
      expect(_dot, findsNothing);
    });

    for (final (result, message) in [
      (const LocationDenied(), 'اجازه دسترسی به موقعیت داده نشده'),
      (const LocationDisabled(), 'موقعیت‌یاب خاموش است'),
      (const LocationUnavailable(), 'موقعیت تو پیدا نشد'),
      (const LocationNoProvider(), 'گوشی نمی‌تواند موقعیت تقریبی بدهد'),
    ]) {
      testWidgets('the button explains ${result.runtimeType}', (tester) async {
        final picker = _Picker();
        await picker.open(tester, initial: MapPoint(35.7, 51.4));
        await tester.tap(find.byTooltip('موقعیت من'));
        await tester.pump();
        await picker.location.answer(tester, result);
        expect(find.textContaining(message), findsOneWidget);
        _expectAt(tester, const LatLng(35.7, 51.4));
      });
    }

    testWidgets('an older position centres the map without a dot', (
      tester,
    ) async {
      final picker = _Picker();
      await picker.open(tester, initial: MapPoint(35.7, 51.4));
      await tester.tap(find.byTooltip('موقعیت من'));
      await tester.pump();
      await picker.location.answer(
        tester,
        const LocationFound(_user, older: true),
      );
      _expectAt(tester, _user);
      expect(_dot, findsNothing);
      expect(find.textContaining('آخرین جای شناخته‌شده'), findsOneWidget);
    });

    testWidgets('a late fix leaves a tapped map alone', (tester) async {
      final picker = _Picker();
      await picker.open(tester);
      await _tapMap(tester);
      expect(_pin, findsOneWidget);
      final before = _camera(tester).center;

      await picker.location.answer(tester, const LocationFound(_user));

      expect(_camera(tester).center, before);
    });

    testWidgets('a late fix leaves a panned map alone', (tester) async {
      final picker = _Picker();
      await picker.open(tester);
      await tester.drag(find.byType(FlutterMap), const Offset(120, 80));
      await tester.pump(const Duration(seconds: 1));
      final panned = _camera(tester).center;
      expect(panned, isNot(_tehran));

      await picker.location.answer(tester, const LocationFound(_user));

      expect(_camera(tester).center, panned);
    });

    testWidgets('a late fix leaves a picked search result alone', (
      tester,
    ) async {
      final picker = _Picker();
      await picker.open(tester);
      await _submit(tester, 'توچال');
      await tester.tap(find.byKey(const Key('place-0')));
      await tester.pumpAndSettle();

      await picker.location.answer(tester, const LocationFound(_user));

      _expectAt(tester, const LatLng(35.884, 51.419));
    });

    testWidgets('closing the screen cancels a pending request', (tester) async {
      final picker = _Picker();
      await picker.open(tester);
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      expect(picker.location.cancels, 1);
      // The late answer of a closed screen changes nothing.
      await picker.location.answer(tester, const LocationFound(_user));
      expect(tester.takeException(), isNull);
      expect(picker.popped, isNull);
    });

    testWidgets('closing after the answer cancels nothing', (tester) async {
      final picker = _Picker();
      await picker.open(tester);
      await picker.location.answer(tester, const LocationDenied());
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      expect(picker.location.cancels, 0);
    });

    test('channel answers are read defensively', () {
      final found = UserLocation.parse({
        'status': 'ok',
        'latitude': 35.5,
        'longitude': 51.5,
      });
      expect((found as LocationFound).position, const LatLng(35.5, 51.5));
      expect(found.older, isFalse);
      final older = UserLocation.parse({
        'status': 'ok',
        'latitude': 35.5,
        'longitude': 51.5,
        'older': true,
      });
      expect((older as LocationFound).older, isTrue);
      expect(
        UserLocation.parse({'status': 'no_provider'}),
        isA<LocationNoProvider>(),
      );
      expect(UserLocation.parse({'status': 'denied'}), isA<LocationDenied>());
      expect(
        UserLocation.parse({'status': 'disabled'}),
        isA<LocationDisabled>(),
      );
      for (final bad in <Object?>[
        null,
        'ok',
        {'status': 'ok'},
        {'status': 'ok', 'latitude': 91.0, 'longitude': 0.0},
        {'status': 'ok', 'latitude': double.nan, 'longitude': 0.0},
        {'status': 'other'},
      ]) {
        expect(UserLocation.parse(bad), isA<LocationUnavailable>());
      }
    });

    testWidgets('the channel names and failures', (tester) async {
      final methods = <String>[];
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        UserLocation.channel,
        (call) async {
          methods.add(call.method);
          throw PlatformException(code: 'x');
        },
      );
      addTearDown(
        () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          UserLocation.channel,
          null,
        ),
      );
      expect(await const UserLocation().current(), isA<LocationUnavailable>());
      await const UserLocation().cancel();
      expect(methods, ['getCurrent', 'cancel']);
    });
  });

  group('search', () {
    testWidgets('only on submit, and a result becomes the point', (
      tester,
    ) async {
      final picker = _Picker();
      await picker.open(tester, initial: MapPoint(35.7, 51.4));

      await tester.enterText(_field, 'توچال');
      await tester.pump(const Duration(seconds: 3));
      expect(picker.adapter.requests, isEmpty);

      await tester.testTextInput.receiveAction(TextInputAction.search);
      await tester.pumpAndSettle();
      expect(picker.adapter.requests, hasLength(1));
      expect(find.text('توچال، تهران'), findsOneWidget);
      // The attribution stays beside the results.
      expect(find.textContaining('OpenStreetMap'), findsOneWidget);

      await tester.tap(find.byKey(const Key('place-1')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('place-0')), findsNothing);
      expect(_pin, findsOneWidget);
      _expectAt(tester, const LatLng(35.823, 51.427));
      expect(tester.testTextInput.isVisible, isFalse);

      await tester.tap(_use);
      await tester.pumpAndSettle();
      expect(picker.popped, MapPoint(35.823, 51.427));
    });

    testWidgets('the search button works too; blank is ignored', (
      tester,
    ) async {
      final picker = _Picker();
      await picker.open(tester, initial: MapPoint(35.7, 51.4));
      await _submit(tester, '   ');
      expect(picker.adapter.requests, isEmpty);

      await tester.enterText(_field, '  دربند ');
      await tester.tap(find.byTooltip('جستجو'));
      await tester.pumpAndSettle();
      expect(picker.adapter.requests.single.uri.queryParameters['q'], 'دربند');
    });

    for (final (name, handler, message) in <(String, FakeHandler, String)>[
      ('nothing', (r) => jsonBody(200, <Object>[]), 'مکانی پیدا نشد'),
      ('an error status', (r) => jsonBody(503, null), 'جستجو ناموفق بود'),
      ('a redirect', (r) => jsonBody(302, null), 'جستجو ناموفق بود'),
      ('not a list', (r) => jsonBody(200, {'a': 1}), 'جستجو ناموفق بود'),
      (
        'a network error',
        (r) => throw const FormatException('offline'),
        'جستجو ناموفق بود',
      ),
    ]) {
      testWidgets('says so on $name', (tester) async {
        final picker = _Picker(geocoder: handler);
        await picker.open(tester, initial: MapPoint(35.7, 51.4));
        await _submit(tester, 'x');
        expect(find.textContaining(message), findsOneWidget);
      });
    }

    testWidgets('shows loading; a stale answer never replaces a newer one', (
      tester,
    ) async {
      final answers = <Completer<ResponseBody>>[];
      final picker = _Picker(
        geocoder: (r) {
          final answer = Completer<ResponseBody>();
          answers.add(answer);
          return answer.future;
        },
      );
      await picker.open(tester, initial: MapPoint(35.7, 51.4));

      await tester.enterText(_field, 'a');
      await tester.testTextInput.receiveAction(TextInputAction.search);
      await tester.pump();
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      await tester.tap(find.byTooltip('جستجو'));
      await tester.enterText(_field, 'b');
      await tester.tap(find.byTooltip('جستجو'));
      await tester.pump(const Duration(seconds: 2));
      // Never two at once.
      expect(answers, hasLength(1));

      answers[0].complete(jsonBody(200, [_placeJson('old', '35.0', '51.0')]));
      await tester.pump();
      await tester.pump(const Duration(seconds: 2));
      expect(find.text('old'), findsNothing);
      // The one in between was never sent.
      expect(answers, hasLength(2));
      expect(picker.adapter.requests.last.uri.queryParameters['q'], 'b');

      answers[1].complete(jsonBody(200, [_placeJson('new', '35.0', '51.0')]));
      await tester.pumpAndSettle();
      expect(find.text('new'), findsOneWidget);
    });

    testWidgets('is hidden when unconfigured', (tester) async {
      final picker = _Picker(searchConfigured: false);
      await picker.open(tester, initial: MapPoint(35.7, 51.4));
      expect(_field, findsNothing);
      expect(_use, findsOneWidget);
    });

    testWidgets('the field keeps focus when the keyboard appears', (
      tester,
    ) async {
      final picker = _Picker();
      await picker.open(tester);
      await picker.location.answer(tester, const LocationFound(_user));
      addTearDown(tester.view.resetViewInsets);
      final field = tester.state<State>(_field);
      final map = tester.state<State>(find.byType(FlutterMap));
      await tester.tap(_field);
      await tester.pump();

      // The keyboard slides in, then the user types.
      tester.view.viewInsets = const FakeViewPadding(bottom: 600);
      await tester.pumpAndSettle();
      expect(tester.testTextInput.isVisible, isTrue);
      expect(tester.state<State>(_field), same(field));
      expect(tester.state<State>(find.byType(FlutterMap)), same(map));
      tester.testTextInput.enterText('دربند');
      await tester.pump();
      expect(find.text('دربند'), findsOneWidget);

      // Closing it brings the hint and the button back around the same field.
      tester.view.resetViewInsets();
      await tester.pumpAndSettle();
      expect(tester.state<State>(_field), same(field));
      expect(tester.state<State>(find.byType(FlutterMap)), same(map));
      _expectAt(tester, _user);
    });

    testWidgets('fits a small screen with the keyboard open', (tester) async {
      final picker = _Picker(
        geocoder: (r) => jsonBody(200, [
          for (var i = 0; i < 5; i++)
            _placeJson('مکان بسیار بلند ' * 12, '35.$i', '51.0'),
        ]),
      );
      await picker.open(tester, initial: MapPoint(35.7, 51.4));
      // 360 x 560 dp with a 300 dp keyboard; an overflow fails the test.
      tester.view.physicalSize = const Size(1080, 1680);
      tester.view.viewInsets = const FakeViewPadding(bottom: 900);
      await tester.pumpAndSettle();
      await _submit(tester, 'x');
      expect(find.byKey(const Key('place-0')), findsOneWidget);
      expect(find.textContaining('OpenStreetMap'), findsOneWidget);
      expect(tester.takeException(), isNull);

      tester.view.viewInsets = FakeViewPadding.zero;
      await tester.pumpAndSettle();
      expect(_use, findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  });

  group('geocoder client', () {
    test('sends nothing of ours, even with a session', () async {
      final adapter = FakeAdapter((r) => jsonBody(200, _found));
      final container = ProviderContainer(
        overrides: [
          secureKeyValueStoreProvider.overrideWithValue(MemoryKeyValueStore()),
        ],
      );
      addTearDown(container.dispose);
      await container
          .read(sessionStoreProvider)
          .saveTokens(TokenPair.fromJson(tokensJson()));
      // Our client, with its token interceptor, exists as in the app.
      container.read(authApiProvider);
      final dio = container.read(placeSearchDioProvider)
        ..httpClientAdapter = adapter;

      await container
          .read(placeSearchProvider)!
          .search('توچال', language: 'fa');

      expect(dio, isNot(same(container.read(dioProvider))));
      expect(dio.options.baseUrl, isEmpty);
      expect(dio.options.followRedirects, isFalse);
      final request = adapter.requests.single;
      final headers = {
        for (final entry in request.headers.entries)
          entry.key.toLowerCase(): entry.value,
      };
      expect(headers.keys, unorderedEquals(['accept', 'user-agent']));
      expect(headers['user-agent'], 'Dongino (io.github.opendong.dongino)');
      expect(request.uri.scheme, 'https');
      expect(request.uri.host, 'nominatim.openstreetmap.org');
      expect(request.uri.path, '/search');
      expect(request.uri.queryParameters, {
        'q': 'توچال',
        'format': 'jsonv2',
        'limit': '5',
        'accept-language': 'fa',
      });
    });

    test('waits a second between requests', () async {
      var now = DateTime(2026);
      final waits = <Duration>[];
      final search = PlaceSearch(
        Dio()
          ..httpClientAdapter = FakeAdapter((r) => jsonBody(200, <Object>[])),
        url: AppConfig.defaultMapSearchUrl,
        now: () => now,
        wait: (d) async {
          waits.add(d);
          now = now.add(d);
        },
      );
      await search.search('a', language: 'fa');
      expect(waits, isEmpty);
      now = now.add(const Duration(milliseconds: 300));
      await search.search('b', language: 'fa');
      expect(waits, [const Duration(milliseconds: 700)]);
      now = now.add(const Duration(seconds: 2));
      await search.search('c', language: 'fa');
      expect(waits, hasLength(1));
      // A clock set back cannot stall it.
      now = now.subtract(const Duration(days: 1));
      await search.search('d', language: 'fa');
      expect(waits.last, kPlaceSearchInterval);
    });

    test('errors carry neither the address nor the query', () async {
      final search = PlaceSearch(
        Dio()..httpClientAdapter = FakeAdapter((r) => jsonBody(500, null)),
        url: AppConfig.defaultMapSearchUrl,
      );
      await expectLater(
        search.search('secret', language: 'fa'),
        throwsA(
          isA<PlaceSearchException>().having(
            (e) => '$e',
            'text',
            isNot(contains('secret')),
          ),
        ),
      );
    });

    test('caps the query', () {
      expect(cleanPlaceQuery('  a  '), 'a');
      expect(cleanPlaceQuery('ک' * 500).runes, hasLength(200));
    });

    test('skips bad entries and caps the names', () {
      final places = parsePlaces([
        null,
        'x',
        {'lat': 35.0, 'lon': 51.0, 'display_name': 'numbers'},
        _placeJson('no number', 'north', '51'),
        _placeJson('too far north', '90.5', '51'),
        _placeJson('too far east', '35', '181'),
        _placeJson('not finite', 'NaN', '51'),
        _placeJson('endless', 'Infinity', '51'),
        _placeJson(' $_override ', '35', '51'),
        _placeJson('a${_override}b\n', '35', '51'),
        _placeJson('n' * 500, '-90', '-180'),
        for (var i = 0; i < 10; i++) _placeJson('p$i', '1', '1'),
      ]);
      expect(places, hasLength(5));
      expect(places[0].name, 'ab');
      expect(places[1].name, hasLength(200));
      expect(places[1].latitude, -90);
    });

    test('only HTTPS addresses with a host are used', () {
      expect(
        AppConfig.usableSearchUrl(''),
        'https://nominatim.openstreetmap.org/search',
      );
      expect(
        AppConfig.usableSearchUrl('https://geo.example.org/search'),
        'https://geo.example.org/search',
      );
      for (final bad in [
        'http://geo.example.org/search',
        'https:///search',
        'geo.example.org',
        'ftp://geo.example.org',
        '::',
      ]) {
        expect(AppConfig.usableSearchUrl(bad), '', reason: bad);
      }
    });
  });
}
