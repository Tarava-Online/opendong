/// Payment card and IBAN (Sheba) input rules, mirrored from the contract. The
/// server stays the authority; these only catch typos before sending.
library;

import 'package:flutter/services.dart';

/// Replaces Persian and Arabic-Indic digits with ASCII ones.
String toAsciiDigits(String input) {
  final out = StringBuffer();
  for (final rune in input.runes) {
    if (rune >= 0x06F0 && rune <= 0x06F9) {
      out.writeCharCode(0x30 + rune - 0x06F0);
    } else if (rune >= 0x0660 && rune <= 0x0669) {
      out.writeCharCode(0x30 + rune - 0x0660);
    } else {
      out.writeCharCode(rune);
    }
  }
  return out.toString();
}

/// Spaces, dashes and the invisible marks that come along with pasted
/// right-to-left text.
bool _isSeparator(int rune) =>
    rune == 0x2D ||
    (rune >= 0x200C && rune <= 0x200F) ||
    (rune >= 0x202A && rune <= 0x202E) ||
    (rune >= 0x2066 && rune <= 0x2069) ||
    String.fromCharCode(rune).trim().isEmpty;

/// What is sent for a card or IBAN field: ASCII digits, upper case, no
/// separators. An empty string means "no value".
String normalizeAccountInput(String input) => String.fromCharCodes(
  toAsciiDigits(input).runes.where((rune) => !_isSeparator(rune)),
).toUpperCase();

/// 16 ASCII digits passing the Luhn check.
bool isValidCardNumber(String normalized) {
  if (!RegExp(r'^[0-9]{16}$').hasMatch(normalized)) return false;
  var sum = 0;
  for (var i = 0; i < 16; i++) {
    var digit = normalized.codeUnitAt(i) - 0x30;
    if (i.isEven) {
      digit *= 2;
      if (digit > 9) digit -= 9;
    }
    sum += digit;
  }
  return sum % 10 == 0;
}

/// "IR" + 24 ASCII digits passing the ISO 13616 mod-97 check.
bool isValidIranianIban(String normalized) {
  if (!RegExp(r'^IR[0-9]{24}$').hasMatch(normalized)) return false;
  final rearranged = normalized.substring(4) + normalized.substring(0, 4);
  var remainder = 0;
  for (final unit in rearranged.codeUnits) {
    // Digits keep their value; letters count as A=10 … Z=35.
    final value = unit <= 0x39 ? unit - 0x30 : unit - 0x41 + 10;
    remainder = (remainder * (value > 9 ? 100 : 10) + value) % 97;
  }
  return remainder == 1;
}

/// `6037 9911 1111 1111`: groups of four separated by spaces.
String groupByFour(String value) {
  final out = StringBuffer();
  for (var i = 0; i < value.length; i++) {
    if (i > 0 && i % 4 == 0) out.write(' ');
    out.writeCharCode(value.codeUnitAt(i));
  }
  return out.toString();
}

/// Keeps an account field normalised and grouped while the user types.
///
/// Over-long input is kept (up to [maxLength]) so that the validator rejects
/// it: cutting a pasted number short could silently produce a different one.
class GroupedAccountFormatter extends TextInputFormatter {
  GroupedAccountFormatter._(this._disallowed, this.maxLength);

  GroupedAccountFormatter.card() : this._(RegExp('[^0-9]'), 32);

  GroupedAccountFormatter.iban() : this._(RegExp('[^0-9A-Z]'), 34);

  final RegExp _disallowed;
  final int maxLength;

  String _clean(String text) =>
      normalizeAccountInput(text).replaceAll(_disallowed, '');

  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    final clean = _clean(newValue.text);
    if (clean.length > maxLength) return oldValue;
    final cursor = newValue.selection.end;
    var before = cursor < 0
        ? clean.length
        : _clean(newValue.text.substring(0, cursor)).length;
    if (before > clean.length) before = clean.length;
    final offset = before == 0 ? 0 : before + (before - 1) ~/ 4;
    return TextEditingValue(
      text: groupByFour(clean),
      selection: TextSelection.collapsed(offset: offset),
    );
  }
}
