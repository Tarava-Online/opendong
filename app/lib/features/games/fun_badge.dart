import 'package:flutter/material.dart';

import '../../theme/app_typography.dart';

/// The colours of the [FunBadge] for one brightness: a warm gradient (orange
/// to pink) and the text colour on it. The text meets a contrast ratio of at
/// least 4.5 against both ends of the gradient.
class FunBadgeColors {
  const FunBadgeColors._(this.from, this.to, this.text);

  final Color from;
  final Color to;
  final Color text;

  static const light = FunBadgeColors._(
    Color(0xFFFFC38A),
    Color(0xFFFFADC6),
    Color(0xFF4A1500),
  );

  static const dark = FunBadgeColors._(
    Color(0xFFFF9D5C),
    Color(0xFFFF84AB),
    Color(0xFF2B0A00),
  );

  static FunBadgeColors of(Brightness brightness) =>
      brightness == Brightness.dark ? dark : light;

  /// The lower WCAG contrast ratio of [text] against the two gradient ends.
  double get minContrast {
    final a = _ratio(text, from);
    final b = _ratio(text, to);
    return a < b ? a : b;
  }

  static double _ratio(Color a, Color b) {
    final la = a.computeLuminance();
    final lb = b.computeLuminance();
    final hi = la > lb ? la : lb;
    final lo = la > lb ? lb : la;
    return (hi + 0.05) / (lo + 0.05);
  }
}

/// The playful "fun" chip that marks spicy (adults only) content: a 🌶️, the
/// [label] in bold, on a warm orange-to-pink gradient.
class FunBadge extends StatelessWidget {
  const FunBadge({
    required this.label,
    this.locked = false,
    this.compact = false,
    super.key,
  });

  final String label;

  /// Adds a small lock after the text (the content cannot be opened yet).
  final bool locked;

  /// A smaller chip for crowded rows.
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final colors = FunBadgeColors.of(Theme.of(context).brightness);
    final size = compact ? 11.0 : 12.0;
    return Container(
      padding: EdgeInsets.symmetric(
        horizontal: compact ? 8 : 10,
        vertical: compact ? 2 : 4,
      ),
      decoration: BoxDecoration(
        gradient: LinearGradient(colors: [colors.from, colors.to]),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text('🌶️', style: TextStyle(fontSize: size + 1)),
          const SizedBox(width: 4),
          Text(
            label,
            style: AppTypography.labelLg.copyWith(
              color: colors.text,
              fontSize: size,
              fontWeight: FontWeight.w800,
            ),
          ),
          if (locked) ...[
            const SizedBox(width: 3),
            Icon(Icons.lock_outline, size: size + 1, color: colors.text),
          ],
        ],
      ),
    );
  }
}
