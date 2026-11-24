import 'package:flutter/material.dart';

/// Spacing, radius and motion tokens from docs/design/tokens.md, exposed as a
/// [ThemeExtension] (read with `Theme.of(context).extension<AppTokens>()!`).
@immutable
class AppTokens extends ThemeExtension<AppTokens> {
  const AppTokens({
    this.spaceXs = 4,
    this.spaceSm = 8,
    this.spaceMd = 12,
    this.spaceLg = 16,
    this.spaceXl = 24,
    this.spaceSection = 24,
    this.pageMargin = 16,
    this.radiusSm = 6,
    this.radiusMd = 12,
    this.radiusLg = 16,
    this.radiusXl = 20,
    this.radiusFull = 9999,
  });

  final double spaceXs;
  final double spaceSm;
  final double spaceMd;
  final double spaceLg;
  final double spaceXl;
  final double spaceSection;
  final double pageMargin;
  final double radiusSm;
  final double radiusMd;
  final double radiusLg;
  final double radiusXl;
  final double radiusFull;

  static const AppTokens standard = AppTokens();

  @override
  AppTokens copyWith({
    double? spaceXs,
    double? spaceSm,
    double? spaceMd,
    double? spaceLg,
    double? spaceXl,
    double? spaceSection,
    double? pageMargin,
    double? radiusSm,
    double? radiusMd,
    double? radiusLg,
    double? radiusXl,
    double? radiusFull,
  }) => AppTokens(
    spaceXs: spaceXs ?? this.spaceXs,
    spaceSm: spaceSm ?? this.spaceSm,
    spaceMd: spaceMd ?? this.spaceMd,
    spaceLg: spaceLg ?? this.spaceLg,
    spaceXl: spaceXl ?? this.spaceXl,
    spaceSection: spaceSection ?? this.spaceSection,
    pageMargin: pageMargin ?? this.pageMargin,
    radiusSm: radiusSm ?? this.radiusSm,
    radiusMd: radiusMd ?? this.radiusMd,
    radiusLg: radiusLg ?? this.radiusLg,
    radiusXl: radiusXl ?? this.radiusXl,
    radiusFull: radiusFull ?? this.radiusFull,
  );

  @override
  AppTokens lerp(ThemeExtension<AppTokens>? other, double t) {
    if (other is! AppTokens) return this;
    double l(double a, double b) => a + (b - a) * t;
    return AppTokens(
      spaceXs: l(spaceXs, other.spaceXs),
      spaceSm: l(spaceSm, other.spaceSm),
      spaceMd: l(spaceMd, other.spaceMd),
      spaceLg: l(spaceLg, other.spaceLg),
      spaceXl: l(spaceXl, other.spaceXl),
      spaceSection: l(spaceSection, other.spaceSection),
      pageMargin: l(pageMargin, other.pageMargin),
      radiusSm: l(radiusSm, other.radiusSm),
      radiusMd: l(radiusMd, other.radiusMd),
      radiusLg: l(radiusLg, other.radiusLg),
      radiusXl: l(radiusXl, other.radiusXl),
      radiusFull: l(radiusFull, other.radiusFull),
    );
  }
}

/// Motion durations and curves. Honour `MediaQuery.disableAnimations`
/// (reduced motion) by using [AppMotion.resolve].
abstract final class AppMotion {
  static const Duration stateChange = Duration(milliseconds: 100);
  static const Duration surfaceEnter = Duration(milliseconds: 220);
  static const Duration surfaceExit = Duration(milliseconds: 150);

  static const Curve stateChangeCurve = Curves.easeOut;
  static const Curve surfaceEnterCurve = Cubic(0.2, 0, 0, 1);
  static const Curve surfaceExitCurve = Cubic(0.3, 0, 1, 1);

  /// Returns [Duration.zero] when the user asked to reduce motion.
  static Duration resolve(BuildContext context, Duration duration) =>
      MediaQuery.disableAnimationsOf(context) ? Duration.zero : duration;
}
