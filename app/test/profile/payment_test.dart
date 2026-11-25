import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/core/payment.dart';
import 'package:dongino/features/auth/auth_error_text.dart';
import 'package:dongino/features/profile/profile_edit_screen.dart';
import 'package:dongino/features/profile/profile_screen.dart';
import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

/// Passes Luhn.
const validCard = '6037991111111112';

/// Passes mod 97 (check digits computed for an all-synthetic account).
const validIban = 'IR580540105180021273113007';

void main() {
  group('digit normalisation', () {
    test('Persian and Arabic-Indic digits become ASCII', () {
      expect(toAsciiDigits('۰۱۲۳۴۵۶۷۸۹'), '0123456789');
      expect(toAsciiDigits('٠١٢٣٤٥٦٧٨٩'), '0123456789');
      expect(toAsciiDigits('IR ۱۲ a'), 'IR 12 a');
    });

    test('separators and invisible marks are dropped, letters upper-cased', () {
      // Right-to-left mark and no-break space, as they come with pasted text.
      final rlm = String.fromCharCode(0x200F);
      final nbsp = String.fromCharCode(0xA0);
      expect(
        normalizeAccountInput('$rlm۶۰۳۷ ۹۹۱۱-1111${nbsp}1112$rlm'),
        validCard,
      );
      expect(
        normalizeAccountInput('${rlm}ir58 0540 1051 8002 1273 1130 07$rlm'),
        validIban,
      );
      expect(normalizeAccountInput(' - '), '');
    });
  });

  group('Luhn', () {
    test('accepts valid 16-digit numbers', () {
      expect(isValidCardNumber(validCard), isTrue);
      expect(isValidCardNumber('4111111111111111'), isTrue);
    });

    test('rejects a wrong check digit, length or characters', () {
      expect(isValidCardNumber('6037991111111111'), isFalse);
      expect(isValidCardNumber('603799111111111'), isFalse);
      expect(isValidCardNumber('${validCard}0'), isFalse);
      expect(isValidCardNumber('603799111111111a'), isFalse);
      expect(isValidCardNumber(''), isFalse);
    });
  });

  group('IBAN mod 97', () {
    test('accepts a valid Iranian IBAN', () {
      expect(isValidIranianIban(validIban), isTrue);
    });

    test('rejects wrong checksum, country, length or characters', () {
      expect(isValidIranianIban('IR590540105180021273113007'), isFalse);
      expect(isValidIranianIban('IR580540105180021273113070'), isFalse);
      expect(isValidIranianIban('DE89370400440532013000'), isFalse);
      expect(isValidIranianIban(validIban.substring(0, 25)), isFalse);
      expect(isValidIranianIban('IR58054010518002127311300A'), isFalse);
      expect(isValidIranianIban(validIban.substring(2)), isFalse);
    });
  });

  group('input formatter', () {
    TextEditingValue format(GroupedAccountFormatter f, String text) =>
        f.formatEditUpdate(
          TextEditingValue.empty,
          TextEditingValue(
            text: text,
            selection: TextSelection.collapsed(offset: text.length),
          ),
        );

    test('groups by four with the cursor at the end', () {
      final value = format(GroupedAccountFormatter.card(), '۶۰۳۷۹۹۱۱۱');
      expect(value.text, '6037 9911 1');
      expect(value.selection.end, value.text.length);
      expect(
        format(GroupedAccountFormatter.iban(), validIban.toLowerCase()).text,
        'IR58 0540 1051 8002 1273 1130 07',
      );
    });

    test('keeps the cursor next to the edited digit', () {
      final value = GroupedAccountFormatter.card().formatEditUpdate(
        TextEditingValue.empty,
        const TextEditingValue(
          text: '12345 678',
          selection: TextSelection.collapsed(offset: 5),
        ),
      );
      expect(value.text, '1234 5678');
      expect(value.selection.end, 6);
    });

    test('does not silently cut an over-long number', () {
      final long = format(GroupedAccountFormatter.card(), '${validCard}99');
      expect(normalizeAccountInput(long.text), '${validCard}99');
      expect(isValidCardNumber(normalizeAccountInput(long.text)), isFalse);
    });
  });

  group('validators', () {
    final l10n = lookupAppLocalizations(const Locale('en'));

    test('card and IBAN may be empty', () {
      expect(cardValidator(l10n, ''), isNull);
      expect(ibanValidator(l10n, null), isNull);
      expect(cardValidator(l10n, '1234'), l10n.cardInvalid);
      expect(ibanValidator(l10n, 'IR12'), l10n.ibanInvalid);
    });

    test('display name: 1..64 code points, no control characters', () {
      expect(displayNameValidator(l10n, '  '), l10n.fieldRequired);
      expect(displayNameValidator(l10n, 'س' * 64), isNull);
      expect(displayNameValidator(l10n, '😀' * 64), isNull);
      expect(displayNameValidator(l10n, 'a' * 65), l10n.displayNameInvalid);
      expect(displayNameValidator(l10n, 'a\u0007b'), l10n.displayNameInvalid);
    });
  });

  group('error mapping', () {
    ApiException classify(int status, Object? data, {String? retryAfter}) {
      final options = RequestOptions(path: '/v1/me');
      return ApiException.fromDio(
        DioException(
          requestOptions: options,
          response: Response<Object?>(
            requestOptions: options,
            statusCode: status,
            data: data,
            headers: Headers.fromMap({
              if (retryAfter != null) 'retry-after': [retryAfter],
            }),
          ),
        ),
      );
    }

    test('every profile error code has its own message', () {
      final l10n = lookupAppLocalizations(const Locale('fa'));
      final cases = {
        (400, 'invalid_display_name'): l10n.errorInvalidDisplayName,
        (400, 'invalid_card'): l10n.errorInvalidCard,
        (400, 'invalid_iban'): l10n.errorInvalidIban,
        (400, 'unsupported_image'): l10n.errorUnsupportedImage,
        (413, 'too_large'): l10n.errorImageTooLarge,
        (400, 'weak_password'): l10n.errorWeakPassword,
        (400, 'invalid_email'): l10n.errorInvalidEmail,
        (400, 'invalid_code'): l10n.errorInvalidCode,
        (403, 'wrong_password'): l10n.errorWrongPassword,
        (401, 'unauthenticated'): l10n.errorInvalidToken,
        (404, 'not_found'): l10n.errorNotFound,
        (409, 'balance_not_zero'): l10n.errorBalanceNotZero,
        (429, 'rate_limited'): l10n.errorRateLimitedNoWait,
        (503, 'unavailable'): l10n.errorUnavailable,
      };
      for (final entry in cases.entries) {
        final (status, code) = entry.key;
        expect(
          authErrorText(l10n, classify(status, {'error': code})),
          entry.value,
          reason: code,
        );
      }
      expect(
        authErrorText(l10n, classify(422, {'detail': <Object>[]})),
        l10n.errorValidation,
      );
      expect(
        authErrorText(
          l10n,
          classify(429, {'error': 'rate_limited'}, retryAfter: '30'),
        ),
        l10n.errorRateLimited(30),
      );
    });

    test('413 and 415 without an error body are still explained', () {
      expect(classify(413, '<html>').code, ApiErrorCode.tooLarge);
      expect(classify(415, null).code, ApiErrorCode.unsupportedImage);
    });
  });

  test('export file name carries the date only', () {
    expect(
      exportFileName(DateTime(2026, 3, 5, 23, 59)),
      'dongino-export-2026-03-05.json',
    );
  });
}
