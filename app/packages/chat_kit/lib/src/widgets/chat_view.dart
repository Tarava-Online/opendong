import 'package:flutter/material.dart';

import '../composer_controller.dart';
import '../controller.dart';
import '../errors.dart';
import '../strings.dart';
import '../theme.dart';
import 'bubble.dart';
import 'composer.dart';
import 'parts.dart';

/// The whole conversation: connection banner, pinned bar, message list
/// (newest at the bottom, history paging on scroll up, date separators,
/// unread divider, jump-to-latest button), typing indicator and composer.
///
/// The host owns the [ChatController] (calls `open()` and `dispose()`).
class ChatView extends StatefulWidget {
  const ChatView({
    super.key,
    required this.controller,
    this.strings,
    this.theme,
    this.readOnlyBuilder,
  });

  final ChatController controller;

  /// Replaces the composer's read-only banner. Called with the server's
  /// `read_only_reason` (null when none); returning null keeps the banner.
  final Widget? Function(BuildContext context, String? reason)? readOnlyBuilder;

  /// Wraps the view in a [ChatKitScope] when given.
  final ChatStrings? strings;
  final ChatTheme? theme;

  @override
  State<ChatView> createState() => _ChatViewState();
}

class _ChatViewState extends State<ChatView> {
  final ScrollController _scroll = ScrollController();
  final ChatComposerController _composer = ChatComposerController();
  bool _showJump = false;

  ChatController get _chat => widget.controller;

  @override
  void initState() {
    super.initState();
    _scroll.addListener(_onScroll);
    _chat.addListener(_afterChange);
    WidgetsBinding.instance.addPostFrameCallback((_) => _reportRead());
  }

  @override
  void dispose() {
    _chat.removeListener(_afterChange);
    _scroll.dispose();
    _composer.dispose();
    super.dispose();
  }

  bool get _atBottom => !_scroll.hasClients || _scroll.position.pixels < 48;

  void _onScroll() {
    final show = _scroll.hasClients && _scroll.position.pixels > 200;
    if (show != _showJump) setState(() => _showJump = show);
    if (_scroll.hasClients && _scroll.position.extentAfter < 300) {
      _chat.loadOlder();
    }
    if (_atBottom) _reportRead();
  }

  void _afterChange() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _reportRead();
    });
  }

  void _reportRead() {
    if (!_atBottom || _chat.phase != ChatPhase.ready) return;
    final msgs = _chat.messages;
    if (msgs.isNotEmpty) _chat.reportViewed(msgs.last.seq);
  }

  void _jumpToLatest() {
    _scroll.animateTo(0,
        duration: const Duration(milliseconds: 250), curve: Curves.easeOut);
    _chat.clearUnreadDivider();
  }

  @override
  Widget build(BuildContext context) {
    final body = ListenableBuilder(
      listenable: _chat,
      builder: (context, _) => Column(children: [
        ChatConnectionBanner(chat: _chat),
        if (_chat.pin != null) ChatPinnedBar(pin: _chat.pin!),
        Expanded(child: _buildBody(context)),
        ChatTypingIndicator(chat: _chat),
        ChatComposer(
          chat: _chat,
          composer: _composer,
          readOnlyBuilder: widget.readOnlyBuilder,
        ),
      ]),
    );
    if (widget.strings == null && widget.theme == null) return body;
    return ChatKitScope(
      strings: widget.strings ?? const DefaultChatStrings(),
      theme: widget.theme,
      child: body,
    );
  }

  Widget _buildBody(BuildContext context) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    switch (_chat.phase) {
      case ChatPhase.idle:
      case ChatPhase.loading:
        if (_chat.isEmpty) {
          return Center(
              child: Column(mainAxisSize: MainAxisSize.min, children: [
            const CircularProgressIndicator(key: Key('chat-loading')),
            const SizedBox(height: 8),
            Text(strings.loading, style: theme.metaStyle),
          ]));
        }
      case ChatPhase.error:
        return Center(
          key: const Key('chat-error'),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text(strings.loadError, style: theme.bodyStyle),
            TextButton(
                key: const Key('chat-error-retry'),
                onPressed: _chat.retryLoad,
                child: Text(strings.retry)),
          ]),
        );
      case ChatPhase.lostAccess:
        return Center(
            key: const Key('chat-lost'),
            child: Text(strings.errorText(ChatErrorCode.notFound),
                style: theme.bodyStyle));
      case ChatPhase.ended:
        return const SizedBox.shrink();
      case ChatPhase.ready:
        break;
    }
    final items = _chat.items;
    if (items.isEmpty) {
      return Center(
          key: const Key('chat-empty'),
          child: Text(strings.empty,
              style: theme.bodyStyle.copyWith(color: theme.muted)));
    }
    return Stack(children: [
      ListView.builder(
        key: const Key('chat-list'),
        controller: _scroll,
        reverse: true,
        padding: const EdgeInsets.symmetric(vertical: 8),
        itemCount: items.length + (_chat.loadingOlder ? 1 : 0),
        itemBuilder: (context, index) {
          if (index == items.length) {
            return const Padding(
                padding: EdgeInsets.all(8),
                child: Center(child: CircularProgressIndicator()));
          }
          return _buildItem(context, items[items.length - 1 - index]);
        },
      ),
      if (_showJump)
        PositionedDirectional(
          end: 12,
          bottom: 12,
          child: Badge(
            isLabelVisible: _chat.unreadCount > 0,
            label: Text('${_chat.unreadCount}'),
            child: FloatingActionButton.small(
              key: const Key('jump-to-latest'),
              tooltip: strings.scrollToBottom,
              onPressed: _jumpToLatest,
              child: const Icon(Icons.keyboard_arrow_down),
            ),
          ),
        ),
    ]);
  }

  Widget _buildItem(BuildContext context, ChatListItem item) {
    final strings = ChatKitScope.stringsOf(context);
    final theme = ChatKitScope.themeOf(context);
    switch (item) {
      case DateSeparatorItem():
        final now = _chat.clock.now();
        final today = DateTime(now.year, now.month, now.day);
        final label = item.day == today
            ? strings.today
            : item.day == today.subtract(const Duration(days: 1))
                ? strings.yesterday
                : strings.dateLabel(item.day);
        return Center(
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text(label,
                key: const Key('date-separator'),
                style: theme.metaStyle.copyWith(color: theme.muted)),
          ),
        );
      case UnreadDividerItem():
        return Container(
          key: const Key('unread-divider'),
          color: theme.banner,
          padding: const EdgeInsets.symmetric(vertical: 4),
          margin: const EdgeInsets.symmetric(vertical: 4),
          child: Center(
              child: Text('${strings.unreadDivider} (${item.count})',
                  style: theme.metaStyle)),
        );
      case OutboxItem():
        return ChatOutboxBubble(
          entry: item.entry,
          onRetry: () => _chat.retryOutbox(item.entry.clientMsgId),
          onDiscard: () => _chat.discardOutbox(item.entry.clientMsgId),
        );
      case MessageItem():
        final m = item.message;
        return ChatMessageBubble(
          message: m,
          isMine: item.isMine,
          myUserId: _chat.myUserId,
          tick: item.tick,
          showSender: item.showSender,
          onLongPress: () => showChatMessageActions(context,
              chat: _chat, composer: _composer, message: m),
          onReactionTap: (key, on) => _chat.react(m.id, key, on: on),
        );
    }
  }
}
