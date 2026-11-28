/// Place search through a Nominatim geocoder, a third party (see the threat
/// model). It has its own HTTP client: our API's base URL, token and headers
/// never reach it. Nothing is cached on disk, and neither the query nor the
/// URL is logged (errors carry both, so they are not passed on).
///
/// The public server's usage policy: search only when the user asks, at most
/// one request a second, no parallel requests, and a User-Agent naming the
/// app.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../config/app_config.dart';

const int kPlaceQueryMaxLength = 200;
const int kPlaceNameMaxLength = 200;
const int kPlaceResultLimit = 5;

/// Names the app, and nothing about its user.
const String kPlaceSearchUserAgent = 'Dongino (io.github.opendong.dongino)';

/// The pause between the end of one request and the start of the next.
const Duration kPlaceSearchInterval = Duration(seconds: 1);

class Place {
  const Place({
    required this.name,
    required this.latitude,
    required this.longitude,
  });

  final String name;
  final double latitude;
  final double longitude;
}

/// The search did not answer. Says nothing more, on purpose.
class PlaceSearchException implements Exception {
  const PlaceSearchException();
}

/// Trimmed and capped; empty means there is nothing to search for.
String cleanPlaceQuery(String input) {
  final runes = input.trim().runes;
  return runes.length <= kPlaceQueryMaxLength
      ? String.fromCharCodes(runes)
      : String.fromCharCodes(runes.take(kPlaceQueryMaxLength)).trim();
}

/// Control characters and the bidirectional controls, which could make a name
/// from outside reorder the text around it.
bool _hidden(int rune) =>
    rune < 0x20 ||
    (rune >= 0x7F && rune <= 0x9F) ||
    rune == 0x061C ||
    rune == 0x200E ||
    rune == 0x200F ||
    (rune >= 0x202A && rune <= 0x202E) ||
    (rune >= 0x2066 && rune <= 0x2069) ||
    rune == 0xFEFF;

/// The usable entries of a `jsonv2` answer; bad ones are skipped.
List<Place> parsePlaces(List<Object?> entries) {
  final places = <Place>[];
  for (final entry in entries) {
    if (places.length == kPlaceResultLimit) break;
    if (entry case {
      'lat': final String lat,
      'lon': final String lon,
      'display_name': final String displayName,
    }) {
      final latitude = double.tryParse(lat);
      final longitude = double.tryParse(lon);
      final name = String.fromCharCodes(
        displayName.runes
            .where((r) => !_hidden(r))
            .take(kPlaceNameMaxLength),
      ).trim();
      // `abs() <= x` is false for NaN too.
      if (latitude != null &&
          longitude != null &&
          latitude.abs() <= 90 &&
          longitude.abs() <= 180 &&
          name.isNotEmpty) {
        places.add(
          Place(name: name, latitude: latitude, longitude: longitude),
        );
      }
    }
  }
  return places;
}

/// One per app, so that its limits hold across screens.
class PlaceSearch {
  PlaceSearch(
    this._dio, {
    required this.url,
    DateTime Function()? now,
    Future<void> Function(Duration)? wait,
  }) : _now = now ?? DateTime.now,
       _wait = wait ?? ((d) => Future<void>.delayed(d));

  final Dio _dio;
  final String url;
  final DateTime Function() _now;
  final Future<void> Function(Duration) _wait;

  Future<void> _queue = Future<void>.value();
  DateTime? _lastEnd;
  int _newest = 0;

  /// Drops searches still waiting for their turn.
  void abandon() => _newest++;

  /// The places matching [query], or null when a newer call or [abandon] made
  /// this one pointless before it was sent. [language] is the app's.
  Future<List<Place>?> search(String query, {required String language}) {
    final text = cleanPlaceQuery(query);
    if (text.isEmpty) return Future.value(const <Place>[]);
    final ticket = ++_newest;
    // One at a time, in call order.
    final result = _queue.then((_) async {
      if (ticket != _newest) return null;
      await _pause();
      if (ticket != _newest) return null;
      try {
        return await _send(text, language);
      } finally {
        _lastEnd = _now();
      }
    });
    _queue = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  Future<void> _pause() async {
    final last = _lastEnd;
    if (last == null) return;
    var left = kPlaceSearchInterval - _now().difference(last);
    // A clock set back must not stall the search.
    if (left > kPlaceSearchInterval) left = kPlaceSearchInterval;
    if (left > Duration.zero) await _wait(left);
  }

  Future<List<Place>> _send(String query, String language) async {
    try {
      final response = await _dio.get<Object?>(
        url,
        // Nothing about the user: no position, no view box.
        queryParameters: {
          'q': query,
          'format': 'jsonv2',
          'limit': kPlaceResultLimit,
          'accept-language': language,
        },
      );
      final data = response.data;
      if (data is List<Object?>) return parsePlaces(data);
    } on DioException {
      // Reported below, without the address and so without the query.
    }
    throw const PlaceSearchException();
  }
}

/// The geocoder's own client: no base URL, no interceptor of ours.
final placeSearchDioProvider = Provider<Dio>((ref) {
  final dio = Dio(
    BaseOptions(
      connectTimeout: const Duration(seconds: 10),
      sendTimeout: const Duration(seconds: 10),
      receiveTimeout: const Duration(seconds: 15),
      responseType: ResponseType.json,
      // A redirect could send the query somewhere else, even over cleartext.
      followRedirects: false,
      headers: {
        'Accept': 'application/json',
        'User-Agent': kPlaceSearchUserAgent,
      },
    ),
  );
  ref.onDispose(dio.close);
  return dio;
});

/// Null when the build has no usable search address: the field is hidden.
final placeSearchProvider = Provider<PlaceSearch?>((ref) {
  final url = AppConfig.mapSearchUrl;
  return url.isEmpty
      ? null
      : PlaceSearch(ref.watch(placeSearchDioProvider), url: url);
});
