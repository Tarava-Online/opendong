/// Share weights (ضریب) in per mille. Integers only.
library;

import 'formatting.dart';
import 'payment.dart';

const int kMinWeight = 1;
const int kMaxWeight = 1000;
const int kDefaultWeight = 1000;

/// The weights the app offers by name.
const List<int> kWeightPresets = [1000, 750, 500, 250];

/// `500` → `۰٫۵` (Persian) or `0.5`; `1000` → `۱`.
String formatWeight(int permille, {bool persian = true}) {
  final whole = permille ~/ 1000;
  final fraction = (permille % 1000)
      .toString()
      .padLeft(3, '0')
      .replaceFirst(RegExp(r'0+$'), '');
  final text = fraction.isEmpty
      ? '$whole'
      : '$whole${persian ? '٫' : '.'}$fraction';
  return persian ? toPersianDigits(text) : text;
}

/// A custom weight typed by the user (Persian digits accepted): 1..1000, else
/// null.
int? parseWeight(String input) {
  final text = toAsciiDigits(input.trim());
  if (!RegExp(r'^[0-9]{1,4}$').hasMatch(text)) return null;
  final value = int.parse(text);
  return value >= kMinWeight && value <= kMaxWeight ? value : null;
}
