import 'package:flutter/material.dart';

import 'app_colors.dart';
import 'app_icons.dart';
import 'app_skin.dart';
import 'app_tokens.dart';
import 'app_typography.dart';
import 'remote_skin.dart';

abstract final class AppTheme {
  static const double navigationBarHeight = 72;

  /// Visual size of the round back and close button; the tap target stays 48.
  static const double roundButtonSize = 36;

  /// The classic skin.
  static ThemeData get light => lightFor(AppSkin.classic);
  static ThemeData get dark => darkFor(AppSkin.classic);

  /// [remote] is the server's skin, needed for [AppSkin.seasonal].
  static ThemeData lightFor(AppSkin skin, [RemoteSkin? remote]) => _build(
    switch (skin) {
      AppSkin.classic => AppColors.light,
      AppSkin.yalda => AppColors.yaldaLight,
      AppSkin.seasonal => remote!.light,
    },
    AppSkinTheme(skin, remote: remote),
  );

  static ThemeData darkFor(AppSkin skin, [RemoteSkin? remote]) => _build(
    switch (skin) {
      AppSkin.classic => AppColors.dark,
      AppSkin.yalda => AppColors.yaldaDark,
      AppSkin.seasonal => remote!.dark,
    },
    AppSkinTheme(skin, remote: remote),
  );

  static ThemeData _build(ColorScheme scheme, AppSkinTheme skin) {
    const tokens = AppTokens.standard;
    final textTheme = AppTypography.textTheme.apply(
      bodyColor: scheme.onSurface,
      displayColor: scheme.onSurface,
    );
    final outline = BorderSide(color: scheme.outlineVariant);
    OutlineInputBorder inputBorder(Color color, [double width = 1]) =>
        OutlineInputBorder(
          borderRadius: BorderRadius.circular(tokens.radiusMd),
          borderSide: BorderSide(color: color, width: width),
        );
    Color selectedOr(Set<WidgetState> states, Color on, Color off) =>
        states.contains(WidgetState.selected) ? on : off;

    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      scaffoldBackgroundColor: scheme.surface,
      canvasColor: scheme.surface,
      fontFamily: AppTypography.bodyFamily,
      textTheme: textTheme,
      extensions: <ThemeExtension<dynamic>>[tokens, skin],
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          shape: const StadiumBorder(),
          textStyle: AppTypography.labelLg,
          minimumSize: const Size(64, 48),
          padding: const EdgeInsets.symmetric(horizontal: 24),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          backgroundColor: scheme.surfaceContainerLow,
          side: outline,
          shape: const StadiumBorder(),
          textStyle: AppTypography.labelLg,
          minimumSize: const Size(64, 48),
        ),
      ),
      cardTheme: CardThemeData(
        elevation: 0,
        margin: EdgeInsets.zero,
        color: scheme.surfaceContainerLowest,
        surfaceTintColor: Colors.transparent,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(tokens.radiusXl),
          side: outline,
        ),
      ),
      navigationBarTheme: NavigationBarThemeData(
        height: navigationBarHeight,
        elevation: 0,
        backgroundColor: scheme.surfaceContainerLowest,
        surfaceTintColor: Colors.transparent,
        indicatorColor: Colors.transparent,
        iconTheme: WidgetStateProperty.resolveWith(
          (states) => IconThemeData(
            size: 24,
            fill: states.contains(WidgetState.selected) ? 1 : 0,
            color: selectedOr(states, scheme.primary, scheme.onSurfaceVariant),
          ),
        ),
        labelTextStyle: WidgetStateProperty.resolveWith(
          (states) => AppTypography.labelSm.copyWith(
            color: selectedOr(states, scheme.primary, scheme.onSurfaceVariant),
            fontWeight: states.contains(WidgetState.selected)
                ? FontWeight.w700
                : FontWeight.w500,
          ),
        ),
      ),
      floatingActionButtonTheme: FloatingActionButtonThemeData(
        elevation: 0,
        focusElevation: 0,
        hoverElevation: 0,
        highlightElevation: 0,
        backgroundColor: scheme.primary,
        foregroundColor: scheme.onPrimary,
        extendedTextStyle: AppTypography.labelLg,
        shape: const StadiumBorder(),
      ),
      appBarTheme: AppBarTheme(
        elevation: 0,
        scrolledUnderElevation: 0,
        backgroundColor: scheme.surface,
        foregroundColor: scheme.onSurface,
        surfaceTintColor: Colors.transparent,
        shape: Border(bottom: outline),
        titleTextStyle: AppTypography.titleMd.copyWith(color: scheme.onSurface),
      ),
      actionIconTheme: ActionIconThemeData(
        backButtonIconBuilder: (context) =>
            const _RoundIcon(icon: AppIcons.previous),
        closeButtonIconBuilder: (context) =>
            const _RoundIcon(icon: AppIcons.close),
      ),
      chipTheme: ChipThemeData(
        showCheckmark: false,
        shape: const StadiumBorder(),
        color: WidgetStateProperty.resolveWith(
          (states) =>
              selectedOr(states, scheme.primary, scheme.surfaceContainer),
        ),
        side: WidgetStateBorderSide.resolveWith(
          (states) => states.contains(WidgetState.selected)
              ? BorderSide(color: scheme.primary)
              : outline,
        ),
        labelStyle: AppTypography.labelLg.copyWith(
          color: WidgetStateColor.resolveWith(
            (states) => selectedOr(states, scheme.onPrimary, scheme.onSurface),
          ),
        ),
        iconTheme: IconThemeData(size: 18, color: scheme.onSurfaceVariant),
      ),
      segmentedButtonTheme: SegmentedButtonThemeData(
        style: ButtonStyle(
          backgroundColor: WidgetStateProperty.resolveWith(
            (states) =>
                selectedOr(states, scheme.primary, scheme.surfaceContainer),
          ),
          foregroundColor: WidgetStateProperty.resolveWith(
            (states) => selectedOr(states, scheme.onPrimary, scheme.onSurface),
          ),
          side: WidgetStatePropertyAll(outline),
          textStyle: WidgetStatePropertyAll(AppTypography.labelLg),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: scheme.surfaceContainerLow,
        border: inputBorder(scheme.outlineVariant),
        enabledBorder: inputBorder(scheme.outlineVariant),
        focusedBorder: inputBorder(scheme.primary, 2),
        errorBorder: inputBorder(scheme.error),
        focusedErrorBorder: inputBorder(scheme.error, 2),
      ),
      dividerTheme: DividerThemeData(color: scheme.outlineVariant, space: 1),
    );
  }
}

/// The arrow or cross of the app bar in a bordered circle.
class _RoundIcon extends StatelessWidget {
  const _RoundIcon({required this.icon});

  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      width: AppTheme.roundButtonSize,
      height: AppTheme.roundButtonSize,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: scheme.surfaceContainerLow,
        border: Border.all(color: scheme.outlineVariant),
      ),
      child: Icon(icon, size: 20, color: scheme.onSurface),
    );
  }
}
