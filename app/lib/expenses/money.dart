/// Toman amounts as the user types and reads them. Integers only: no
/// fractional type appears anywhere in the money code.
library;

import 'package:flutter/services.dart';

import '../core/formatting.dart';
import '../core/payment.dart';

/// The contract's `Money` range.
const int kMinMoney = 1;
const int kMaxMoney = 1000000000000;

/// Digits of [kMaxMoney]; anything longer is refused while typing.
const int kMaxMoneyDigits = 13;

/// A comma, the Arabic comma and thousands separator, white space and the
/// invisible marks of right-to-left text. A decimal separator is deliberately
/// not among them: dropping it would turn "12.5" into 125.
bool _isSeparator(int rune) =>
    rune == 0x2C ||
    rune == 0x060C ||
    rune == 0x066C ||
    (rune >= 0x200C && rune <= 0x200F) ||
    (rune >= 0x202A && rune <= 0x202E) ||
    (rune >= 0x2066 && rune <= 0x2069) ||
    String.fromCharCode(rune).trim().isEmpty;

final RegExp _digitsOnly = RegExp(r'^[0-9]+$');

/// The ASCII digits of [input] (Persian and Arabic-Indic digits accepted), or
/// null when it holds anything but digits and thousands separators. An empty
/// input gives an empty string.
String? _cleanDigits(String input) {
  final text = String.fromCharCodes(
    toAsciiDigits(input).runes.where((rune) => !_isSeparator(rune)),
  );
  return text.isEmpty || _digitsOnly.hasMatch(text) ? text : null;
}

/// A whole, unsigned number of at most [kMaxMoneyDigits] digits; null for
/// anything else, an empty field included. Ranges are checked by the caller.
int? parseAmount(String input) {
  final digits = _cleanDigits(input);
  if (digits == null || digits.isEmpty || digits.length > kMaxMoneyDigits) {
    return null;
  }
  return int.parse(digits);
}

/// `1250000` → `1,250,000`; a negative value gets a leading U+2212.
String groupThousands(int value) {
  final digits = value.abs().toString();
  final out = StringBuffer(value < 0 ? '−' : '');
  for (var i = 0; i < digits.length; i++) {
    if (i > 0 && (digits.length - i) % 3 == 0) out.write(',');
    out.write(digits[i]);
  }
  return out.toString();
}

/// What an amount field shows for [value].
String amountFieldText(int value, {required bool persian}) {
  final text = groupThousands(value);
  return persian ? toPersianDigits(text) : text;
}

/// Groups an amount while it is typed and refuses anything that is not a whole
/// number, instead of silently removing characters from it.
class AmountInputFormatter extends TextInputFormatter {
  AmountInputFormatter({required this.persian});

  final bool persian;

  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    final digits = _cleanDigits(newValue.text);
    if (digits == null || digits.length > kMaxMoneyDigits) return oldValue;
    if (digits.isEmpty) return TextEditingValue.empty;
    final value = int.parse(digits);
    final text = amountFieldText(value, persian: persian);

    // Keep the cursor behind the same number of digits.
    final cursor = newValue.selection.end;
    var before = cursor < 0
        ? digits.length
        : (_cleanDigits(newValue.text.substring(0, cursor))?.length ??
              digits.length);
    before -= digits.length - value.toString().length;
    var offset = 0;
    for (var seen = 0; offset < text.length && seen < before; offset++) {
      if (text[offset] != ',') seen++;
    }
    return TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(offset: offset),
    );
  }
}
