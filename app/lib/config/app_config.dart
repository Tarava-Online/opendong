import 'package:flutter/foundation.dart';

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
