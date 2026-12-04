import 'package:flutter/material.dart';

import '../controller.dart';
import '../models.dart';
import '../reactions.dart';
import '../store.dart';
import '../text_offsets.dart';
import '../theme.dart';

/// Text with the mention ranges highlighted. Ranges are code points of the
/// stored body and are converted through [TextOffsets] only.
List<InlineSpan> buildMentionSpans(
    String body, List<Mention> mentions, TextStyle base, TextStyle mention) {
  final sorted = [...mentions]..sort((a, b) => a.offset.compareTo(b.offset));
  final spans = <InlineSpan>[];
  var cursor = 0; // UTF-16 index
  for (final m in sorted) {
    final start = TextOffsets.toUtf16(body, m.offset);
    final end = TextOffsets.toUtf16(body, m.offset + m.length);
    if (start < cursor || end > body.length || end <= start) continue;
    if (start > cursor) {
      spans.add(TextSpan(text: body.substring(cursor, start), style: base));
    }
    spans.add(TextSpan(text: body.substring(start, end), style: mention));
    cursor = end;
  }
  if (cursor < body.length) {
    spans.add(TextSpan(text: body.substring(cursor), style: base));
  }
  return spans;
}

IconData tickIcon(ChatTick t) => switch (t) {
      ChatTick.pending => Icons.schedule,
      ChatTick.failed => Icons.error_outline,
      ChatTick.sent => Icons.done,
      ChatTick.seen => Icons.done_all,
    };

/// A sender name; a deleted account is struck through with a marker.
class SenderName extends StatelessWidget {
  const SenderName(this.sender, {super.key, this.style});
  final ChatSender sender;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    final base = style ?? theme.senderStyle;
    if (!sender.deleted) {
      return Text(sender.name, style: base, maxLines: 1, overflow: TextOverflow.ellipsis);
    }
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Icon(Icons.person_off_outlined,
          size: 14, color: theme.muted, semanticLabel: strings.deletedAccount),
      const SizedBox(width: 4),
      Flexible(
        child: Text(sender.name,
            key: const Key('deleted-sender-name'),
            style: base.copyWith(
                decoration: TextDecoration.lineThrough, color: theme.muted),
            maxLines: 1,
            overflow: TextOverflow.ellipsis),
      ),
    ]);
  }
}

class _ReplyBlock extends StatelessWidget {
  const _ReplyBlock(this.reply, this.color, this.textColor);
  final ReplyPreview reply;
  final Color color;
  final Color textColor;

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    final String line;
    switch (reply.state) {
      case ReplyState.visible:
        line = reply.excerpt ?? '';
      case ReplyState.deleted:
        line = strings.messageDeleted;
      case ReplyState.hidden:
      case ReplyState.unknown:
        line = strings.messageHidden;
    }
    final muted = reply.state != ReplyState.visible;
    return Container(
      key: const Key('reply-preview'),
      margin: const EdgeInsets.only(bottom: 4),
      padding: const EdgeInsetsDirectional.only(start: 8, top: 2, bottom: 2),
      decoration: BoxDecoration(
        border: BorderDirectional(start: BorderSide(color: color, width: 3)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (reply.sender != null) SenderName(reply.sender!),
        Text(line,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: theme.bodyStyle.copyWith(
                color: textColor,
                fontStyle: muted ? FontStyle.italic : FontStyle.normal)),
      ]),
    );
  }
}

/// A message of the server, as a bubble.
class ChatMessageBubble extends StatelessWidget {
  const ChatMessageBubble({
    super.key,
    required this.message,
    required this.isMine,
    required this.myUserId,
    this.tick,
    this.showSender = true,
    this.onLongPress,
    this.onReactionTap,
  });

  final ChatMessage message;
  final bool isMine;
  final String myUserId;
  final ChatTick? tick;
  final bool showSender;
  final VoidCallback? onLongPress;
  final void Function(String reactionKey, bool on)? onReactionTap;

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    final bg = isMine ? theme.ownBubble : theme.otherBubble;
    final fg = isMine ? theme.ownText : theme.otherText;
    final m = message;
    final base = theme.bodyStyle.copyWith(color: fg);
    final Widget content;
    if (m.isTombstone) {
      content = Text(strings.messageDeleted,
          key: const Key('tombstone-text'),
          style: base.copyWith(fontStyle: FontStyle.italic, color: theme.muted));
    } else {
      content = Text.rich(
        TextSpan(
            children: buildMentionSpans(
                m.body ?? '',
                m.mentions,
                base,
                base.copyWith(
                    color: theme.mention, fontWeight: FontWeight.w600))),
      );
    }
    final reactions = [for (final r in m.reactions) if (r.isKnown) r];
    final time = strings.timeLabel(m.createdAt.toLocal());
    return Align(
      alignment: isMine
          ? AlignmentDirectional.centerEnd
          : AlignmentDirectional.centerStart,
      child: ConstrainedBox(
        constraints: BoxConstraints(
            maxWidth: MediaQuery.sizeOf(context).width * 0.8),
        child: GestureDetector(
          key: Key('bubble-${m.id}'),
          behavior: HitTestBehavior.opaque,
          onLongPress: onLongPress,
          child: Container(
            margin: EdgeInsets.symmetric(vertical: 2, horizontal: theme.spacing),
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: bg,
              borderRadius: BorderRadius.circular(theme.bubbleRadius),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                if (showSender && !isMine) SenderName(m.sender),
                if (m.replyTo != null && !m.isTombstone)
                  _ReplyBlock(m.replyTo!, theme.mention, fg),
                content,
                if (reactions.isNotEmpty && !m.isTombstone)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Wrap(spacing: 4, runSpacing: 4, children: [
                      for (final r in reactions)
                        _ReactionChip(
                          reaction: r,
                          mine: r.userIds.contains(myUserId),
                          onTap: onReactionTap == null
                              ? null
                              : () => onReactionTap!(
                                  r.reaction, !r.userIds.contains(myUserId)),
                        ),
                    ]),
                  ),
                Padding(
                  padding: const EdgeInsets.only(top: 2),
                  child: Row(mainAxisSize: MainAxisSize.min, children: [
                    if (m.editedAt != null && !m.isTombstone) ...[
                      Text(strings.edited,
                          key: const Key('edited-label'),
                          style: theme.metaStyle.copyWith(color: theme.muted)),
                      const SizedBox(width: 6),
                    ],
                    Text(time,
                        style: theme.metaStyle.copyWith(color: theme.muted)),
                    if (tick != null) ...[
                      const SizedBox(width: 4),
                      Icon(tickIcon(tick!),
                          key: Key('tick-${tick!.name}'),
                          size: 14,
                          color: tick == ChatTick.seen
                              ? theme.tickSeen
                              : theme.tickSent),
                    ],
                  ]),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _ReactionChip extends StatelessWidget {
  const _ReactionChip(
      {required this.reaction, required this.mine, this.onTap});
  final Reaction reaction;
  final bool mine;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final theme = ChatKitScope.themeOf(context);
    return InkWell(
      key: Key('reaction-${reaction.reaction}'),
      borderRadius: BorderRadius.circular(theme.chipRadius),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(theme.chipRadius),
          border: Border.all(color: mine ? theme.mention : theme.muted),
        ),
        child: Text('${chatReactionEmoji[reaction.reaction]} ${reaction.count}',
            style: theme.metaStyle),
      ),
    );
  }
}

/// A message still on the phone (pending clock) or failed (retry, discard).
class ChatOutboxBubble extends StatelessWidget {
  const ChatOutboxBubble(
      {super.key, required this.entry, this.onRetry, this.onDiscard, this.onLongPress});
  final OutboxEntry entry;
  final VoidCallback? onRetry;
  final VoidCallback? onDiscard;
  final VoidCallback? onLongPress;

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    final failed = entry.status == OutboxStatus.failed;
    return Align(
      alignment: AlignmentDirectional.centerEnd,
      child: ConstrainedBox(
        constraints: BoxConstraints(
            maxWidth: MediaQuery.sizeOf(context).width * 0.8),
        child: GestureDetector(
          key: Key('outbox-${entry.clientMsgId}'),
          onLongPress: onLongPress,
          child: Container(
            margin: EdgeInsets.symmetric(vertical: 2, horizontal: theme.spacing),
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: theme.ownBubble,
              borderRadius: BorderRadius.circular(theme.bubbleRadius),
              border: failed ? Border.all(color: theme.error) : null,
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(entry.body,
                    style: theme.bodyStyle.copyWith(color: theme.ownText)),
                const SizedBox(height: 2),
                Row(mainAxisSize: MainAxisSize.min, children: [
                  Icon(failed ? Icons.error_outline : Icons.schedule,
                      key: Key(failed ? 'tick-failed' : 'tick-pending'),
                      size: 14,
                      color: failed ? theme.error : theme.tickSent),
                  const SizedBox(width: 4),
                  Text(
                      failed
                          ? (entry.failureCode == null
                              ? strings.sendFailed
                              : strings.errorText(entry.failureCode!))
                          : strings.sending,
                      style: theme.metaStyle.copyWith(
                          color: failed ? theme.error : theme.muted)),
                ]),
                if (failed)
                  Row(mainAxisSize: MainAxisSize.min, children: [
                    TextButton(
                        key: const Key('outbox-retry'),
                        onPressed: onRetry,
                        child: Text(strings.retry)),
                    TextButton(
                        key: const Key('outbox-discard'),
                        onPressed: onDiscard,
                        child: Text(strings.discard)),
                  ]),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
