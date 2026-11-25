import '../../api/api_error.dart';
import '../../l10n/gen/app_localizations.dart';

/// Localised message for every error code of the contract.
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
    case ApiErrorCode.invalidCard:
      return l10n.errorInvalidCard;
    case ApiErrorCode.invalidIban:
      return l10n.errorInvalidIban;
    case ApiErrorCode.unsupportedImage:
      return l10n.errorUnsupportedImage;
    case ApiErrorCode.tooLarge:
      return l10n.errorImageTooLarge;
    case ApiErrorCode.unauthenticated:
      return l10n.errorInvalidToken;
    case ApiErrorCode.notFound:
      return l10n.errorNotFound;
    case ApiErrorCode.balanceNotZero:
      return l10n.errorBalanceNotZero;
    case ApiErrorCode.invalidGroupName:
      return l10n.errorInvalidGroupName;
    case ApiErrorCode.invalidField:
      return l10n.errorInvalidField;
    case ApiErrorCode.invalidPerson:
      return l10n.errorInvalidPerson;
    case ApiErrorCode.notAdmin:
      return l10n.errorNotAdmin;
    case ApiErrorCode.lastAdmin:
      return l10n.errorLastAdmin;
    case ApiErrorCode.bearerChain:
      return l10n.errorBearerChain;
    case ApiErrorCode.invalidInvite:
      return l10n.errorInvalidInvite;
    case ApiErrorCode.limitReached:
      return l10n.errorLimitReached;
    case ApiErrorCode.validation:
      return l10n.errorValidation;
    case ApiErrorCode.unknown:
      return l10n.errorUnknown;
  }
}
