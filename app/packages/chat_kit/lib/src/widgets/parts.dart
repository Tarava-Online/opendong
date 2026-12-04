import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../composer_controller.dart';
import '../controller.dart';
import '../models.dart';
import '../reactions.dart';
import '../socket_manager.dart';
import '../text_offsets.dart';
import '../theme.dart';

/// Shows "offline" or "connecting" while the socket is not connected.
class ChatConnectionBanner extends StatelessWidget {
  const ChatConnectionBanner({super.key, required this.chat});
  final ChatController chat;

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    final String? text;
    if (chat.isOffline) {
      text = strings.offline;
    } else if (chat.sockets != null &&
        chat.connection != ChatConnectionState.connected) {
      text = chat.connection == ChatConnectionState.ended
          ? null
          : strings.connecting;
    } else {
      text = null;
    }
    if (text == null) return const SizedBox.shrink();
    return Container(
      key: const Key('connection-banner'),
      width: double.infinity,
      color: theme.banner,
      padding: const EdgeInsets.symmetric(vertical: 4, horizontal: 12),
      child: Text(text, style: theme.metaStyle, textAlign: TextAlign.center),
    );
  }
}

class ChatPinnedBar extends StatelessWidget {
  const ChatPinnedBar({super.key, required this.pin, this.onTap});
  final ChatPin pin;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    final body = TextOffsets.take((pin.message.body ?? '').split('\n').first, 80);
    return Material(
      color: theme.banner,
      child: InkWell(
        key: const Key('pinned-bar'),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          child: Row(children: [
            Icon(Icons.push_pin, size: 16, color: theme.mention),
            const SizedBox(width: 8),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(strings.pinnedMessage,
                      style: theme.metaStyle.copyWith(color: theme.mention)),
                  Text(body,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.bodyStyle),
                ],
              ),
            ),
          ]),
        ),
      ),
    );
  }
}

class ChatTypingIndicator extends StatelessWidget {
  const ChatTypingIndicator({super.key, required this.chat});
  final ChatController chat;

  @override
  Widget build(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    final names = chat.typingNames;
    if (names.isEmpty) return const SizedBox.shrink();
    return Padding(
      key: const Key('typing-indicator'),
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 2),
      child: Align(
        alignment: AlignmentDirectional.centerStart,
        child: Text(strings.typing(names),
            style: theme.metaStyle.copyWith(color: theme.muted)),
      ),
    );
  }
}

/// The long-press sheet: reply, react, edit own, delete for everyone, delete
/// for me, pin or unpin, copy. Menus are hints; the server decides.
Future<void> showChatMessageActions(
  BuildContext context, {
  required ChatController chat,
  required ChatComposerController composer,
  required ChatMessage message,
}) {
  final strings = ChatKitScope.stringsOf(context);
  final messenger = ScaffoldMessenger.maybeOf(context);
  return showModalBottomSheet<void>(
    context: context,
    builder: (sheetContext) {
      void close() => Navigator.of(sheetContext).pop();
      Future<void> confirm(
          String text, String yes, Future<void> Function() run) async {
        close();
        final ok = await showDialog<bool>(
          context: context,
          builder: (d) => AlertDialog(
            content: Text(text),
            actions: [
              TextButton(
                  key: const Key('confirm-no'),
                  onPressed: () => Navigator.of(d).pop(false),
                  child: Text(strings.cancel)),
              TextButton(
                  key: const Key('confirm-yes'),
                  onPressed: () => Navigator.of(d).pop(true),
                  child: Text(yes)),
            ],
          ),
        );
        if (ok == true) await run();
      }

      final mine = [
        for (final r in message.reactions)
          if (r.userIds.contains(chat.myUserId)) r.reaction
      ];
      final tiles = <Widget>[
        if (chat.canReact(message))
          Padding(
            key: const Key('reaction-row'),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            child: Wrap(children: [
              for (final k in chatReactionKeys)
                IconButton(
                  key: Key('react-$k'),
                  tooltip: strings.actionReact,
                  onPressed: () {
                    close();
                    chat.react(message.id, k, on: !mine.contains(k)).then((f) {
                      if (f != null) {
                        messenger?.showSnackBar(
                            SnackBar(content: Text(strings.errorText(f.code))));
                      }
                    });
                  },
                  icon: Text(chatReactionEmoji[k]!,
                      style: TextStyle(
                          fontSize: 22,
                          fontWeight: mine.contains(k)
                              ? FontWeight.bold
                              : FontWeight.normal)),
                ),
            ]),
          ),
        if (chat.canReply(message))
          ListTile(
            key: const Key('action-reply'),
            leading: const Icon(Icons.reply),
            title: Text(strings.actionReply),
            onTap: () {
              close();
              composer.startReply(message);
            },
          ),
        if (chat.canEdit(message))
          ListTile(
            key: const Key('action-edit'),
            leading: const Icon(Icons.edit),
            title: Text(strings.actionEdit),
            onTap: () {
              close();
              composer.startEdit(message);
            },
          ),
        if (!message.isTombstone && message.body != null)
          ListTile(
            key: const Key('action-copy'),
            leading: const Icon(Icons.copy),
            title: Text(strings.actionCopy),
            onTap: () {
              close();
              Clipboard.setData(ClipboardData(text: message.body!));
            },
          ),
        if (chat.canPinMessage(message))
          ListTile(
            key: const Key('action-pin'),
            leading: Icon(chat.isPinned(message)
                ? Icons.push_pin_outlined
                : Icons.push_pin),
            title: Text(chat.isPinned(message)
                ? strings.actionUnpin
                : strings.actionPin),
            onTap: () {
              close();
              chat.setPin(chat.isPinned(message) ? null : message.id);
            },
          ),
        if (chat.canDeleteForMe(message))
          ListTile(
            key: const Key('action-delete-me'),
            leading: const Icon(Icons.visibility_off_outlined),
            title: Text(strings.actionDeleteForMe),
            onTap: () => confirm(strings.confirmDeleteForMe,
                strings.actionDeleteForMe, () async {
              await chat.deleteForMe(message.id);
            }),
          ),
        if (chat.canDeleteForEveryone(message))
          ListTile(
            key: const Key('action-delete-all'),
            leading: const Icon(Icons.delete_outline),
            title: Text(strings.actionDeleteEveryone),
            onTap: () => confirm(strings.confirmDeleteEveryone,
                strings.actionDeleteEveryone, () async {
              await chat.deleteForEveryone(message.id);
            }),
          ),
      ];
      return SafeArea(child: SingleChildScrollView(child: Column(mainAxisSize: MainAxisSize.min, children: tiles)));
    },
  );
}
