import 'package:chat_kit/chat_kit.dart';
import 'package:flutter/material.dart';

import '../theme/app_tokens.dart';
import '../theme/app_typography.dart';

/// [ChatTheme] from the app's colour scheme and tokens (light and dark),
/// following the Stitch "Event Chat" screen: own messages in the primary
/// colour, others on the lowest surface container, 20 dp bubbles, a green
/// secondary for mentions.
ChatTheme buildChatTheme(ThemeData theme) {
  final c = theme.colorScheme;
  final tokens = theme.extension<AppTokens>() ?? AppTokens.standard;
  return ChatTheme(
    ownBubble: c.primary,
    ownText: c.onPrimary,
    otherBubble: c.surfaceContainerLowest,
    otherText: c.onSurface,
    mention: c.secondary,
    tickSent: c.onPrimary.withValues(alpha: 0.8),
    tickSeen: c.secondaryContainer,
    error: c.error,
    muted: c.onSurfaceVariant,
    banner: c.surfaceContainer,
    bubbleRadius: tokens.radiusXl,
    chipRadius: tokens.radiusMd,
    bodyStyle: AppTypography.bodyMd.copyWith(color: c.onSurface),
    senderStyle: AppTypography.labelSm.copyWith(color: c.secondary),
    metaStyle: AppTypography.bodySm.copyWith(color: c.onSurfaceVariant),
    spacing: tokens.spaceSm,
  );
}
