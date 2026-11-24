/// Build-time configuration, passed with `--dart-define-from-file=env.json`.
///
/// Values compiled into an APK are readable by anyone holding the APK: never
/// put a secret here.
abstract final class AppConfig {
  /// Base URL of the Dongino server. Empty means "not configured".
  static const String apiBaseUrl = String.fromEnvironment('API_BASE_URL');

  static bool get isServerConfigured => apiBaseUrl.isNotEmpty;
}
