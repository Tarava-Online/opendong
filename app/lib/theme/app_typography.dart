import 'package:flutter/material.dart';

/// Type roles from docs/design/tokens.md. Headings use IBM Plex Sans Arabic,
/// body and labels use Vazirmatn. Number-bearing styles use tabular figures.
abstract final class AppTypography {
  static const String headingFamily = 'IBMPlexSansArabic';
  static const String bodyFamily = 'Vazirmatn';

  static const List<FontFeature> _tabular = [FontFeature.tabularFigures()];

  static TextStyle _style(
    String family,
    double size,
    double line,
    FontWeight weight,
  ) => TextStyle(
    fontFamily: family,
    fontSize: size,
    height: line / size,
    fontWeight: weight,
    fontFeatures: _tabular,
  );

  static final TextStyle displayLg = _style(
    headingFamily, 36, 44, FontWeight.w700);
  static final TextStyle displayLgMobile = _style(
    headingFamily, 28, 36, FontWeight.w700);
  static final TextStyle headlineLg = _style(
    headingFamily, 24, 32, FontWeight.w700);
  static final TextStyle headlineMd = _style(
    headingFamily, 20, 28, FontWeight.w600);
  static final TextStyle titleMd = _style(
    headingFamily, 16, 24, FontWeight.w600);
  static final TextStyle bodyMd = _style(bodyFamily, 14, 22, FontWeight.w400);
  static final TextStyle bodySm = _style(bodyFamily, 12, 18, FontWeight.w400);
  static final TextStyle labelLg = _style(bodyFamily, 14, 20, FontWeight.w600);
  static final TextStyle labelSm = _style(bodyFamily, 11, 16, FontWeight.w500);

  static TextTheme get textTheme => TextTheme(
    displayLarge: displayLg,
    displayMedium: displayLgMobile,
    headlineLarge: headlineLg,
    headlineMedium: headlineMd,
    titleMedium: titleMd,
    bodyMedium: bodyMd,
    bodySmall: bodySm,
    labelLarge: labelLg,
    labelSmall: labelSm,
  );
}
