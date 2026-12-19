/// Several phone numbers typed or pasted in one field. The server stays the
/// authority on what a number is; these rules only catch typos before sending.
library;

import 'payment.dart';

/// The numbers of [input] that look like phone numbers, and how many entries
/// did not. One entry per line, or separated by a comma, a Persian comma, a
/// semicolon or a space. The same number twice counts once.
typedef PhoneList = ({List<String> valid, int invalid});

final RegExp _separators = RegExp(r'[\s,،;؛]+');
/// A dash, and the invisible direction marks that come with pasted
/// right-to-left text (U+200C..200F, U+202A..202E, U+2066..2069).
final RegExp _marks = RegExp(
  '[-${String.fromCharCodes([0x200C])}-${String.fromCharCodes([0x200F])}'
  '${String.fromCharCodes([0x202A])}-${String.fromCharCodes([0x202E])}'
  '${String.fromCharCodes([0x2066])}-${String.fromCharCodes([0x2069])}]',
);
final RegExp _shape = RegExp(r'^\+?[0-9]{8,15}$');

PhoneList parsePhoneList(String input) {
  final valid = <String>[];
  var invalid = 0;
  for (final raw in input.split(_separators)) {
    if (raw.isEmpty) continue;
    final entry = toAsciiDigits(raw).replaceAll(_marks, '');
    if (!_shape.hasMatch(entry)) {
      invalid++;
    } else if (!valid.contains(entry)) {
      valid.add(entry);
    }
  }
  return (valid: valid, invalid: invalid);
}
