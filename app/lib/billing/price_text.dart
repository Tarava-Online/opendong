/// Arithmetic on the price text that the store sends (ADR-0011: the app never
/// hard-codes a price; it derives "per 30 days" and "saving" from the store's
/// own answers). Integers only. Every function answers null when the text is
/// not a plain whole amount, and the screen then shows the store's text alone.
library;

const _persianZero = 0x06F0;
const _arabicZero = 0x0660;
const _groupSeparators = {',', '٬', '،'};

/// The amount in [price] (first run of digits and group separators), in the
/// smallest unit the store writes, or null when there is none or it has a
/// decimal part.
int? priceAmount(String price) => _run(price)?.amount;

/// [price] with its amount replaced by the amount for 30 days of a plan of
/// [days] days (rounded to the nearest whole unit). Digits and the group
/// separator keep the script of [price].
String? pricePer30Days(String price, int days) {
  final run = _run(price);
  if (run == null || days <= 0) return null;
  final per30 = (run.amount * 30 * 2 + days) ~/ (days * 2);
  return price.replaceRange(run.start, run.end, run.format(per30));
}

/// How many percent a plan of [days] days at [price] saves against the
/// 30-day plan at [base30Price]; null when it saves nothing or a price is not
/// a plain amount.
int? savingPercent(String base30Price, String price, int days) {
  final base = priceAmount(base30Price);
  final amount = priceAmount(price);
  if (base == null || amount == null || base <= 0 || days <= 0) return null;
  // 100 - amount*30*100 / (base*days), rounded to the nearest percent.
  final scaled = amount * 30 * 100;
  final divisor = base * days;
  final percent = 100 - (scaled * 2 + divisor) ~/ (divisor * 2);
  return percent > 0 ? percent : null;
}

class _Run {
  const _Run(this.start, this.end, this.amount, this.zero, this.separator);

  final int start;
  final int end;
  final int amount;

  /// Code unit of the digit zero in the script of the text.
  final int zero;
  final String separator;

  String format(int value) {
    final digits = value.toString();
    final out = StringBuffer();
    for (var i = 0; i < digits.length; i++) {
      if (i > 0 && (digits.length - i) % 3 == 0) out.write(separator);
      out.writeCharCode(zero + digits.codeUnitAt(i) - 0x30);
    }
    return out.toString();
  }
}

int? _digit(int unit) {
  if (unit >= 0x30 && unit <= 0x39) return unit - 0x30;
  if (unit >= _persianZero && unit <= _persianZero + 9) {
    return unit - _persianZero;
  }
  if (unit >= _arabicZero && unit <= _arabicZero + 9) return unit - _arabicZero;
  return null;
}

_Run? _run(String text) {
  var start = -1;
  var end = -1;
  var zero = 0x30;
  var separator = ',';
  var amount = 0;
  for (var i = 0; i < text.length; i++) {
    final unit = text.codeUnitAt(i);
    final digit = _digit(unit);
    if (digit != null) {
      if (start < 0) {
        start = i;
        zero = unit - digit;
      }
      amount = amount * 10 + digit;
      end = i + 1;
    } else if (start >= 0 && _groupSeparators.contains(text[i])) {
      separator = text[i];
      // A separator counts only when a digit follows it.
      if (i + 1 >= text.length || _digit(text.codeUnitAt(i + 1)) == null) break;
    } else if (start >= 0) {
      // A decimal mark after the run: not a whole amount.
      if (text[i] == '.' || text[i] == '/' || text[i] == '٫') return null;
      break;
    }
  }
  if (start < 0) return null;
  return _Run(start, end, amount, zero, separator);
}
