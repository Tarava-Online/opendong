import 'package:flutter/material.dart';

import '../../api/event_models.dart';
import '../../core/jalali_format.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'event_format.dart';

/// The event's phase as a small coloured pill.
class PhaseChip extends StatelessWidget {
  const PhaseChip({required this.phase, super.key});

  final EventPhase phase;

  static (Color, Color) colors(ColorScheme scheme, EventPhase phase) =>
      switch (phase) {
        EventPhase.draft => (
          scheme.surfaceContainerHighest,
          scheme.onSurfaceVariant,
        ),
        EventPhase.upcoming => (
          scheme.tertiaryContainer,
          scheme.onTertiaryContainer,
        ),
        EventPhase.active => (
          scheme.primaryContainer,
          scheme.onPrimaryContainer,
        ),
        EventPhase.past => (scheme.surfaceContainerHigh, scheme.onSurface),
        EventPhase.cancelled => (
          scheme.errorContainer,
          scheme.onErrorContainer,
        ),
        EventPhase.finalized || EventPhase.settled => (
          scheme.secondaryContainer,
          scheme.onSecondaryContainer,
        ),
      };

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final (background, foreground) = colors(
      Theme.of(context).colorScheme,
      phase,
    );
    return DecoratedBox(
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(tokens.radiusFull),
      ),
      child: Padding(
        padding: EdgeInsets.symmetric(
          horizontal: tokens.spaceSm,
          vertical: tokens.spaceXs / 2,
        ),
        child: Text(
          phaseLabel(AppLocalizations.of(context), phase),
          style: AppTypography.labelSm.copyWith(color: foreground),
        ),
      ),
    );
  }
}

/// The rounded square with an icon in front of a card or list entry.
class IconBadge extends StatelessWidget {
  const IconBadge({required this.icon, super.key});

  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      width: 40,
      height: 40,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(tokens.radiusMd),
      ),
      child: Icon(icon, size: 22, color: scheme.primary),
    );
  }
}

/// An icon followed by a line of text.
class IconLine extends StatelessWidget {
  const IconLine({required this.icon, required this.text, super.key});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Row(
      children: [
        Icon(icon, size: 18, color: scheme.onSurfaceVariant),
        SizedBox(width: tokens.spaceSm),
        Expanded(child: Text(text, style: AppTypography.bodyMd)),
      ],
    );
  }
}

/// The body of a bottom sheet with a titled form.
class SheetForm extends StatelessWidget {
  const SheetForm({
    required this.formKey,
    required this.title,
    required this.children,
    super.key,
  });

  final GlobalKey<FormState> formKey;
  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.all(tokens.spaceXl),
      child: Form(
        key: formKey,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(title, style: AppTypography.headlineMd),
            for (final child in children) ...[
              SizedBox(height: tokens.spaceLg),
              child,
            ],
          ],
        ),
      ),
    );
  }
}

/// How many messages or shared files are new, as a small filled pill. With
/// [icon] it says by itself what it counts.
class NewsBadge extends StatelessWidget {
  const NewsBadge.messages(this.count, {this.icon, super.key})
    : _files = false,
      _max = 99;

  const NewsBadge.files(this.count, {this.icon, super.key})
    : _files = true,
      // The server lists no more than these.
      _max = EventSummary.maxRecentFiles - 1;

  final int count;
  final IconData? icon;
  final bool _files;
  final int _max;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final text = localDigits(l10n, count > _max ? '$_max+' : '$count');
    return Semantics(
      label: _files ? l10n.newFilesBadge(text) : l10n.unreadMessagesBadge(text),
      excludeSemantics: true,
      child: Container(
        constraints: const BoxConstraints(minWidth: 18, minHeight: 18),
        padding: const EdgeInsets.symmetric(horizontal: 5),
        decoration: BoxDecoration(
          color: scheme.error,
          borderRadius: BorderRadius.circular(tokens.radiusFull),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            if (icon != null) ...[
              Icon(icon, size: 14, color: scheme.onError),
              const SizedBox(width: 3),
            ],
            Text(
              text,
              textDirection: TextDirection.ltr,
              style: AppTypography.labelSm.copyWith(color: scheme.onError),
            ),
          ],
        ),
      ),
    );
  }
}
