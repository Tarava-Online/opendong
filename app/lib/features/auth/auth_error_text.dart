import '../../api/api_error.dart';
import '../../l10n/gen/app_localizations.dart';

/// Localised message for every error the auth endpoints can produce.
String authErrorText(AppLocalizations l10n, ApiException e) {
  switch (e.code) {
    case ApiErrorCode.invalidPhone:
      return l10n.errorInvalidPhone;
    case ApiErrorCode.weakPassword:
      return l10n.errorWeakPassword;
    case ApiErrorCode.invalidDisplayName:
      return l10n.errorInvalidDisplayName;
    case ApiErrorCode.invalidEmail:
      return l10n.errorInvalidEmail;
    case ApiErrorCode.invalidCode:
      return l10n.errorInvalidCode;
    case ApiErrorCode.phoneUnavailable:
      return l10n.errorPhoneUnavailable;
    case ApiErrorCode.invalidCredentials:
      return l10n.errorInvalidCredentials;
    case ApiErrorCode.wrongPassword:
      return l10n.errorWrongPassword;
    case ApiErrorCode.invalidToken:
      return l10n.errorInvalidToken;
    case ApiErrorCode.rateLimited:
      final seconds = e.retryAfterSeconds;
      return seconds == null
          ? l10n.errorRateLimitedNoWait
          : l10n.errorRateLimited(seconds);
    case ApiErrorCode.unavailable:
      return l10n.errorUnavailable;
    case ApiErrorCode.network:
      return l10n.errorNetwork;
    case ApiErrorCode.validation:
    case ApiErrorCode.invalidCard:
    case ApiErrorCode.invalidIban:
    case ApiErrorCode.unsupportedImage:
    case ApiErrorCode.tooLarge:
    case ApiErrorCode.unauthenticated:
    case ApiErrorCode.notFound:
    case ApiErrorCode.balanceNotZero:
    case ApiErrorCode.unknown:
      return l10n.errorUnknown;
  }
}
