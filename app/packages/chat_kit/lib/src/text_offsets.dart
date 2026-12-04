/// The ONE place where Dart UTF-16 indexes and Unicode code point offsets
/// (the unit of the wire contract) are converted.
///
/// Dart `String` indexes count UTF-16 code units; the contract counts code
/// points. A code point outside the BMP (emoji) takes two units.
class TextOffsets {
  const TextOffsets._();

  /// Number of code points in [text].
  static int length(String text) => text.runes.length;

  /// UTF-16 index of the code point at [codePointOffset]. Clamps to the end.
  static int toUtf16(String text, int codePointOffset) {
    if (codePointOffset <= 0) return 0;
    var units = 0;
    var cp = 0;
    for (final rune in text.runes) {
      if (cp == codePointOffset) return units;
      units += rune > 0xFFFF ? 2 : 1;
      cp++;
    }
    return units;
  }

  /// Code point offset of the UTF-16 [utf16Index]. An index in the middle of a
  /// surrogate pair counts as the start of that pair's code point.
  static int toCodePoints(String text, int utf16Index) {
    if (utf16Index <= 0) return 0;
    var units = 0;
    var cp = 0;
    for (final rune in text.runes) {
      final width = rune > 0xFFFF ? 2 : 1;
      if (units + width > utf16Index) return cp;
      units += width;
      cp++;
    }
    return cp;
  }

  /// Substring by code point range.
  static String substring(String text, int offset, int length) {
    final start = toUtf16(text, offset);
    final end = toUtf16(text, offset + length);
    return text.substring(start, end);
  }

  /// The first [max] code points of [text].
  static String take(String text, int max) {
    if (text.runes.length <= max) return text;
    return String.fromCharCodes(text.runes.take(max));
  }
}
