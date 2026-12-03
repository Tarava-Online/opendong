import 'dart:io';

import 'package:dongino/theme/app_theme.dart';
import 'package:dongino/theme/app_tokens.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// Parses the colour table of docs/design/tokens.md: token -> [light, dark].
Map<String, List<Color>> _readTokens() {
  final lines = File('../docs/design/tokens.md').readAsLinesSync();
  final row = RegExp(
    r'^\|\s*([a-z-]+)\s*\|\s*#([0-9A-Fa-f]{6})\s*\|\s*#([0-9A-Fa-f]{6})\s*\|$',
  );
  Color c(String hex) => Color(0xFF000000 | int.parse(hex, radix: 16));
  final out = <String, List<Color>>{};
  for (final line in lines) {
    final m = row.firstMatch(line);
    if (m != null) out[m.group(1)!] = [c(m.group(2)!), c(m.group(3)!)];
  }
  return out;
}

Color _scheme(ColorScheme s, String token) => switch (token) {
  'primary' => s.primary,
  'on-primary' => s.onPrimary,
  'primary-container' => s.primaryContainer,
  'on-primary-container' => s.onPrimaryContainer,
  'secondary' => s.secondary,
  'on-secondary' => s.onSecondary,
  'secondary-container' => s.secondaryContainer,
  'on-secondary-container' => s.onSecondaryContainer,
  'tertiary' => s.tertiary,
  'on-tertiary' => s.onTertiary,
  'tertiary-container' => s.tertiaryContainer,
  'on-tertiary-container' => s.onTertiaryContainer,
  'error' => s.error,
  'on-error' => s.onError,
  'error-container' => s.errorContainer,
  'on-error-container' => s.onErrorContainer,
  'surface' => s.surface,
  'surface-dim' => s.surfaceDim,
  'surface-bright' => s.surfaceBright,
  'surface-container-lowest' => s.surfaceContainerLowest,
  'surface-container-low' => s.surfaceContainerLow,
  'surface-container' => s.surfaceContainer,
  'surface-container-high' => s.surfaceContainerHigh,
  'surface-container-highest' => s.surfaceContainerHighest,
  'on-surface' => s.onSurface,
  'on-surface-variant' => s.onSurfaceVariant,
  'outline' => s.outline,
  'outline-variant' => s.outlineVariant,
  'inverse-surface' => s.inverseSurface,
  'inverse-on-surface' => s.onInverseSurface,
  'inverse-primary' => s.inversePrimary,
  _ => throw StateError('Unmapped colour token: $token'),
};

void main() {
  final tokens = _readTokens();

  test('tokens.md colour table is fully parsed', () {
    expect(tokens.length, 31);
  });

  for (final entry in tokens.entries) {
    test('${entry.key} matches ColorScheme (light and dark)', () {
      expect(_scheme(AppTheme.light.colorScheme, entry.key), entry.value[0]);
      expect(_scheme(AppTheme.dark.colorScheme, entry.key), entry.value[1]);
    });
  }

  test('text and background pairs have a contrast of at least 4.5', () {
    double contrast(Color a, Color b) {
      final x = a.computeLuminance() + 0.05;
      final y = b.computeLuminance() + 0.05;
      return x > y ? x / y : y / x;
    }

    for (final s in [AppTheme.light.colorScheme, AppTheme.dark.colorScheme]) {
      final pairs = <String, (Color, Color)>{
        'primary': (s.onPrimary, s.primary),
        'secondary': (s.onSecondary, s.secondary),
        'secondary container': (s.onSecondaryContainer, s.secondaryContainer),
        'secondary text on surface': (s.secondary, s.surface),
        'secondary text on card': (s.secondary, s.surfaceContainerLowest),
        'error text on surface': (s.error, s.surface),
        'surface': (s.onSurface, s.surface),
        'muted text on surface': (s.onSurfaceVariant, s.surfaceContainer),
      };
      for (final MapEntry(:key, :value) in pairs.entries) {
        expect(
          contrast(value.$1, value.$2),
          greaterThanOrEqualTo(4.5),
          reason: '$key (${s.brightness.name})',
        );
      }
    }
  });

  test('theme is Material 3 with design-token components', () {
    final t = AppTheme.light;
    expect(t.useMaterial3, isTrue);
    expect(t.navigationBarTheme.height, 72);
    expect(t.cardTheme.elevation, 0);
    expect(t.extension<AppTokens>()!.radiusXl, 20);
    expect(t.textTheme.displayLarge!.fontSize, 36);
    expect(t.textTheme.bodyMedium!.fontFamily, 'Vazirmatn');
    expect(
      t.textTheme.titleMedium!.fontFeatures,
      contains(const FontFeature.tabularFigures()),
    );
  });
}
