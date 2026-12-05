import 'errors.dart';

/// All user-visible text. [DefaultChatStrings] is English; the app subclasses
/// it (or implements this) to supply Persian and its own date format.
abstract class ChatStrings {
  const ChatStrings();

  String get messageDeleted;
  String get messageHidden;
  String get deletedAccount;
  String get edited;
  String get sending;
  String get sendFailed;
  String get retry;
  String get discard;
  String get composerHint;
  String get send;
  String get cancel;
  String get replyingTo;
  String get editingMessage;
  String get readOnlyDraft;
  String get readOnlyCancelled;
  String get readOnlyGeneric;
  String get empty;
  String get loading;
  String get loadError;
  String get offline;
  String get connecting;
  String get unreadDivider;
  String get scrollToBottom;
  String get pinnedMessage;
  String get actionReply;
  String get actionReact;
  String get actionEdit;
  String get actionDeleteEveryone;
  String get actionDeleteForMe;
  String get actionPin;
  String get actionUnpin;
  String get actionCopy;
  String get confirmDeleteEveryone;
  String get confirmDeleteForMe;
  String get mentionNoResults;
  String get today;
  String get yesterday;
  String typing(List<String> names);
  String charactersLeft(int n);
  String dateLabel(DateTime day);
  String timeLabel(DateTime t);
  String errorText(ChatErrorCode code);
}

class DefaultChatStrings extends ChatStrings {
  const DefaultChatStrings();

  @override
  String get messageDeleted => 'This message was deleted';
  @override
  String get messageHidden => 'Message hidden';
  @override
  String get deletedAccount => 'deleted account';
  @override
  String get edited => 'edited';
  @override
  String get sending => 'Sending';
  @override
  String get sendFailed => 'Not sent';
  @override
  String get retry => 'Retry';
  @override
  String get discard => 'Discard';
  @override
  String get composerHint => 'Message';
  @override
  String get send => 'Send';
  @override
  String get cancel => 'Cancel';
  @override
  String get replyingTo => 'Replying to';
  @override
  String get editingMessage => 'Editing message';
  @override
  String get readOnlyDraft => 'The chat opens when the event is published.';
  @override
  String get readOnlyCancelled => 'This event is cancelled; the chat is read-only.';
  @override
  String get readOnlyGeneric => 'You cannot write in this chat.';
  @override
  String get empty => 'No messages yet';
  @override
  String get loading => 'Loading';
  @override
  String get loadError => 'Could not load the chat';
  @override
  String get offline => 'Offline';
  @override
  String get connecting => 'Connecting';
  @override
  String get unreadDivider => 'Unread messages';
  @override
  String get scrollToBottom => 'Jump to latest';
  @override
  String get pinnedMessage => 'Pinned message';
  @override
  String get actionReply => 'Reply';
  @override
  String get actionReact => 'React';
  @override
  String get actionEdit => 'Edit';
  @override
  String get actionDeleteEveryone => 'Delete for everyone';
  @override
  String get actionDeleteForMe => 'Delete for me';
  @override
  String get actionPin => 'Pin';
  @override
  String get actionUnpin => 'Unpin';
  @override
  String get actionCopy => 'Copy';
  @override
  String get confirmDeleteEveryone => 'Delete this message for everyone?';
  @override
  String get confirmDeleteForMe => 'Hide this message from you?';
  @override
  String get mentionNoResults => 'No one found';
  @override
  String get today => 'Today';
  @override
  String get yesterday => 'Yesterday';

  @override
  String typing(List<String> names) {
    if (names.isEmpty) return '';
    if (names.length == 1) return '${names.first} is typing';
    if (names.length == 2) return '${names[0]} and ${names[1]} are typing';
    return 'Several people are typing';
  }

  @override
  String charactersLeft(int n) => '$n';

  static const _months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', //
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];

  @override
  String dateLabel(DateTime day) =>
      '${_months[day.month - 1]} ${day.day}, ${day.year}';

  @override
  String timeLabel(DateTime t) =>
      '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';

  @override
  String errorText(ChatErrorCode code) => switch (code) {
        ChatErrorCode.invalidMessage => 'This message is not allowed',
        ChatErrorCode.invalidMention => 'A mention is not valid',
        ChatErrorCode.chatReadOnly => 'The chat is read-only',
        ChatErrorCode.notMessageEditor => 'Only the sender can edit',
        ChatErrorCode.notAdmin => 'Only organizers and admins can do this',
        ChatErrorCode.notFound => 'Not found',
        ChatErrorCode.senderDeleted => 'That account was deleted',
        ChatErrorCode.messageDeleted => 'The message was deleted',
        ChatErrorCode.editWindowClosed => 'Too old to edit',
        ChatErrorCode.limitReached => 'Reaction limit reached',
        ChatErrorCode.rateLimited => 'Too many requests, try again shortly',
        ChatErrorCode.unavailable => 'Service unavailable',
        _ => 'Something went wrong',
      };
}
