const List<String> _persianDigits = [
  '۰', '۱', '۲', '۳', '۴', '۵', '۶', '۷', '۸', '۹', //
];

/// Replaces ASCII digits (and Arabic-Indic digits) in [input] with Persian ones.
String toPersianDigits(String input) {
  final out = StringBuffer();
  for (final rune in input.runes) {
    if (rune >= 0x30 && rune <= 0x39) {
      out.write(_persianDigits[rune - 0x30]);
    } else if (rune >= 0x0660 && rune <= 0x0669) {
      out.write(_persianDigits[rune - 0x0660]);
    } else {
      out.writeCharCode(rune);
    }
  }
  return out.toString();
}

/// Formats an integer amount of toman, e.g. `۱,۲۵۰,۰۰۰ تومان`.
///
/// Amounts are integers everywhere in Dongino; a `double` does not compile.
/// Negative amounts get a leading minus sign (U+2212) after the digits are
/// grouped, e.g. `−۱,۰۰۰ تومان`.
String formatToman(int amount) {
  final negative = amount < 0;
  final digits = amount.abs().toString();
  final grouped = StringBuffer();
  for (var i = 0; i < digits.length; i++) {
    if (i > 0 && (digits.length - i) % 3 == 0) grouped.write(',');
    grouped.write(digits[i]);
  }
  final sign = negative ? '−' : '';
  return '${toPersianDigits('$sign$grouped')} تومان';
}
