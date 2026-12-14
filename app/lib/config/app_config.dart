import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show appFlavor;

/// Build-time configuration, passed with `--dart-define-from-file=env.json`.
///
/// Values compiled into an APK are readable by anyone holding the APK: never
/// put a secret here.
abstract final class AppConfig {
  /// Base URL of the Dongino server. Empty means "not configured".
  static const String _rawApiBaseUrl = String.fromEnvironment('API_BASE_URL');

  /// The configured server, or empty when it may not be used.
  static String get apiBaseUrl =>
      usableBaseUrl(_rawApiBaseUrl, debug: kDebugMode);

  static bool get isServerConfigured => apiBaseUrl.isNotEmpty;

  /// The public privacy policy. Opened in the external browser from the
  /// profile menu and the purchase screen (Cafe Bazaar requires it to be
  /// reachable); it is a plain link to our own page, never a payment link.
  static const String privacyPolicyUrl =
      'https://dongino.tarava.online/privacy/';

  static const String _rawBilling = String.fromEnvironment('BILLING');

  /// True only in the `bazaar` flavor (`--dart-define=BILLING=bazaar`): the
  /// purchase screen talks to Cafe Bazaar through the native bridge. Any
  /// other value, and every other flavor, has no way to buy (ADR-0011).
  static bool get useBazaarBilling => bazaarBillingFor(
    flavor: appFlavor,
    billing: _rawBilling,
  );

  /// Both the flavor and the define must say `bazaar`: a define alone on
  /// another flavor (whose manifest has no Bazaar) sells nothing.
  @visibleForTesting
  static bool bazaarBillingFor({String? flavor, required String billing}) =>
      flavor == 'bazaar' && billing == 'bazaar';

  /// Whether the Cafe Bazaar build offers the gift code field. Stays false
  /// until Cafe Bazaar agrees in writing (ADR-0011, "Gift codes").
  static const bool _giftCodesInBazaar = false;

  /// Whether this build lets the user enter a gift code. A running gift is
  /// shown in every build.
  static bool get giftCodesOffered =>
      giftCodesOfferedFor(flavor: appFlavor, billing: _rawBilling);

  /// Either mark of the Bazaar build is enough to hide the field.
  @visibleForTesting
  static bool giftCodesOfferedFor({String? flavor, required String billing}) =>
      _giftCodesInBazaar || (flavor != 'bazaar' && billing != 'bazaar');

  static const String _rawMapTileUrl = String.fromEnvironment('MAP_TILE_URL');

  /// The public OpenStreetMap tile server (see its usage policy before
  /// shipping to many users).
  static const String defaultMapTileUrl =
      'https://tile.openstreetmap.org/{z}/{x}/{y}.png';

  /// The `{z}/{x}/{y}` template of the map picker; HTTPS only. Empty when
  /// MAP_TILE_URL is set but unusable: the map picker is then hidden rather
  /// than sending locations to a server the build did not ask for.
  static String get mapTileUrl => usableTileUrl(_rawMapTileUrl);

  static bool get isMapConfigured => mapTileUrl.isNotEmpty;

  static const String _rawMapSearchUrl = String.fromEnvironment(
    'MAP_SEARCH_URL',
  );

  /// The public Nominatim server (see its usage policy before shipping to
  /// many users).
  static const String defaultMapSearchUrl =
      'https://nominatim.openstreetmap.org/search';

  /// The place search of the map picker; HTTPS only. Empty when
  /// MAP_SEARCH_URL is set but unusable: the search field is then hidden
  /// rather than sending queries to a server the build did not ask for.
  static String get mapSearchUrl => usableSearchUrl(_rawMapSearchUrl);

  /// [url] if it is an HTTPS address with a host, the public default when
  /// nothing was configured, else empty.
  static String usableSearchUrl(String url) {
    if (url.isEmpty) return defaultMapSearchUrl;
    final uri = Uri.tryParse(url);
    final ok = uri != null && uri.isScheme('https') && uri.host.isNotEmpty;
    return ok ? url : '';
  }

  /// [url] if it is an HTTPS `{z}/{x}/{y}` template, the public default when
  /// nothing was configured, else empty.
  static String usableTileUrl(String url) {
    if (url.isEmpty) return defaultMapTileUrl;
    final uri = Uri.tryParse(url);
    final ok =
        uri != null &&
        uri.isScheme('https') &&
        uri.host.isNotEmpty &&
        url.contains('{z}') &&
        url.contains('{x}') &&
        url.contains('{y}');
    return ok ? url : '';
  }

  /// [url] when the app may talk to it, else empty. Dart's HTTP client ignores
  /// Android's network security config, so cleartext is refused here too:
  /// `http://` only reaches this device (`adb reverse`) and only in debug
  /// builds.
  static String usableBaseUrl(String url, {required bool debug}) {
    final uri = Uri.tryParse(url);
    if (uri == null) return '';
    if (uri.isScheme('https')) return url;
    final loopback = uri.host == '127.0.0.1' || uri.host == 'localhost';
    return debug && uri.isScheme('http') && loopback ? url : '';
  }
}
