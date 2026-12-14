import 'dart:ui';

/// The WCAG contrast ratio of two opaque colours.
double contrastRatio(Color a, Color b) {
  final x = a.computeLuminance() + 0.05;
  final y = b.computeLuminance() + 0.05;
  return x > y ? x / y : y / x;
}
