import 'package:flutter/material.dart';

import '../composer_controller.dart';
import '../controller.dart';
import '../models.dart';
import '../text_offsets.dart';
import '../theme.dart';

/// Multi-line composer with reply/edit bar, mention picker and send button.
/// Read-only conversations (draft, cancelled) show the reason instead.
class ChatComposer extends StatelessWidget {
  const ChatComposer({
    super.key,
    required this.chat,
    required this.composer,
    this.readOnlyBuilder,
  });

  /// See [ChatView.readOnlyBuilder].
  final Widget? Function(BuildContext context, String? reason)? readOnlyBuilder;

  final ChatController chat;
  final ChatComposerController composer;

  /// Phase 2: images. Renders nothing yet.
  Widget get attachmentSlot => const SizedBox.shrink();

  Future<void> _submit() async {
    final text = composer.text.text;
    final editing = composer.editing;
    final drafts = composer.mentions;
    final replyTo = composer.replyTo;
    if (text.trim().isEmpty) return;
    if (editing != null) {
      final f = await chat.editMessage(editing.id, text, mentions: drafts);
      if (f == null) composer.clear();
    } else {
      final ok = await chat.send(text, mentions: drafts, replyToId: replyTo?.id);
      if (ok) composer.clear();
    }
  }

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    return ListenableBuilder(
      listenable: Listenable.merge([chat, composer]),
      builder: (context, _) {
        if (!chat.canPost) {
          final custom = readOnlyBuilder?.call(context, chat.readOnlyReason);
          if (custom != null) return custom;
          final reason = switch (chat.readOnlyReason) {
            'draft' => strings.readOnlyDraft,
            'cancelled' => strings.readOnlyCancelled,
            _ => strings.readOnlyGeneric,
          };
          return Container(
            key: const Key('composer-readonly'),
            width: double.infinity,
            color: theme.banner,
            padding: const EdgeInsets.all(12),
            child: Row(children: [
              Icon(Icons.lock_outline, size: 18, color: theme.muted),
              const SizedBox(width: 8),
              Expanded(child: Text(reason, style: theme.bodyStyle)),
            ]),
          );
        }
        final query = composer.mentionQuery;
        final matches = query == null
            ? const <ChatMember>[]
            : [
                for (final m in chat.members)
                  if (m.canPost &&
                      m.userId != chat.myUserId &&
                      m.name.toLowerCase().contains(query.toLowerCase()))
                    m
              ];
        final context0 = composer.replyTo ?? composer.editing;
        final len = TextOffsets.length(composer.text.text);
        return Column(mainAxisSize: MainAxisSize.min, children: [
          if (query != null)
            Material(
              key: const Key('mention-picker'),
              color: theme.otherBubble,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 180),
                child: matches.isEmpty
                  ? Padding(
                      padding: const EdgeInsets.all(12),
                      child: Text(strings.mentionNoResults,
                          style: theme.bodyStyle.copyWith(color: theme.muted)))
                  : ListView(shrinkWrap: true, children: [
                      for (final m in matches)
                        ListTile(
                          key: Key('mention-${m.userId}'),
                          dense: true,
                          title: Text(m.name),
                          onTap: () => composer.insertMention(m),
                        ),
                    ]),
              ),
            ),
          if (context0 != null)
            Container(
              key: const Key('composer-context'),
              color: theme.banner,
              padding: const EdgeInsetsDirectional.only(start: 12, end: 4),
              child: Row(children: [
                Icon(composer.editing != null ? Icons.edit : Icons.reply,
                    size: 18, color: theme.muted),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    composer.editing != null
                        ? strings.editingMessage
                        : '${strings.replyingTo} ${context0.sender.name}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: theme.metaStyle,
                  ),
                ),
                IconButton(
                  key: const Key('composer-cancel-context'),
                  tooltip: strings.cancel,
                  icon: const Icon(Icons.close, size: 18),
                  onPressed: composer.cancelContext,
                ),
              ]),
            ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
            child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
              attachmentSlot,
              Expanded(
                child: TextField(
                  key: const Key('composer-field'),
                  controller: composer.text,
                  focusNode: composer.focusNode,
                  minLines: 1,
                  maxLines: 5,
                  keyboardType: TextInputType.multiline,
                  textInputAction: TextInputAction.newline,
                  onChanged: (_) => chat.userTyping(),
                  decoration: InputDecoration(
                    hintText: strings.composerHint,
                    counterText: len > 3800 ? strings.charactersLeft(4000 - len) : '',
                    border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(theme.bubbleRadius)),
                    isDense: true,
                  ),
                ),
              ),
              IconButton(
                key: const Key('composer-send'),
                tooltip: strings.send,
                icon: const Icon(Icons.send),
                onPressed: composer.text.text.trim().isEmpty || len > 4000
                    ? null
                    : _submit,
              ),
            ]),
          ),
        ]);
      },
    );
  }
}
