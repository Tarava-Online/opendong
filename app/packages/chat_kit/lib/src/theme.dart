import 'package:flutter/material.dart';

import 'strings.dart';

/// Colours, radii and text styles of the chat widgets. Mirrors the idea of
/// the host's design tokens without importing them.
@immutable
class ChatTheme {
  const ChatTheme({
    required this.ownBubble,
    required this.ownText,
    required this.otherBubble,
    required this.otherText,
    required this.mention,
    required this.tickSent,
    required this.tickSeen,
    required this.error,
    required this.muted,
    required this.banner,
    required this.bubbleRadius,
    required this.chipRadius,
    required this.bodyStyle,
    required this.senderStyle,
    required this.metaStyle,
    this.spacing = 8,
  });

  factory ChatTheme.fromTheme(ThemeData t) {
    final c = t.colorScheme;
    return ChatTheme(
      ownBubble: c.primaryContainer,
      ownText: c.onPrimaryContainer,
      otherBubble: c.surfaceContainerHighest,
      otherText: c.onSurface,
      mention: c.primary,
      tickSent: c.onSurfaceVariant,
      tickSeen: c.primary,
      error: c.error,
      muted: c.onSurfaceVariant,
      banner: c.secondaryContainer,
      bubbleRadius: 16,
      chipRadius: 12,
      bodyStyle: t.textTheme.bodyMedium ?? const TextStyle(fontSize: 14),
      senderStyle: (t.textTheme.labelMedium ?? const TextStyle(fontSize: 12))
          .copyWith(fontWeight: FontWeight.w600),
      metaStyle: t.textTheme.labelSmall ?? const TextStyle(fontSize: 11),
    );
  }

  final Color ownBubble;
  final Color ownText;
  final Color otherBubble;
  final Color otherText;
  final Color mention;
  final Color tickSent;
  final Color tickSeen;
  final Color error;
  final Color muted;
  final Color banner;
  final double bubbleRadius;
  final double chipRadius;
  final TextStyle bodyStyle;
  final TextStyle senderStyle;
  final TextStyle metaStyle;
  final double spacing;
}

/// Supplies strings and theme to the chat widgets. Without it the widgets use
/// [DefaultChatStrings] and a theme derived from `Theme.of(context)`.
class ChatKitScope extends InheritedWidget {
  const ChatKitScope({
    super.key,
    required this.strings,
    this.theme,
    required super.child,
  });

  final ChatStrings strings;
  final ChatTheme? theme;

  static ChatStrings stringsOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<ChatKitScope>()?.strings ??
      const DefaultChatStrings();

  static ChatTheme themeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<ChatKitScope>()?.theme ??
      ChatTheme.fromTheme(Theme.of(context));

  @override
  bool updateShouldNotify(ChatKitScope old) =>
      old.strings != strings || old.theme != theme;
}
