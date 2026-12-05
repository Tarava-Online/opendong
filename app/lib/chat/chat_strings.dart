import 'package:chat_kit/chat_kit.dart';

import '../core/jalali_format.dart';
import '../l10n/gen/app_localizations.dart';

/// The chat's visible text, from the app's ARB files (Persian first). Dates
/// are Jalali and digits follow the app language.
class AppChatStrings extends ChatStrings {
  const AppChatStrings(this.l10n);

  final AppLocalizations l10n;

  @override
  String get messageDeleted => l10n.chatMessageDeleted;
  @override
  String get messageHidden => l10n.chatMessageHidden;
  @override
  String get deletedAccount => l10n.chatDeletedAccount;
  @override
  String get edited => l10n.chatEdited;
  @override
  String get sending => l10n.chatSending;
  @override
  String get sendFailed => l10n.chatSendFailed;
  @override
  String get retry => l10n.chatRetry;
  @override
  String get discard => l10n.chatDiscard;
  @override
  String get composerHint => l10n.chatComposerHint;
  @override
  String get send => l10n.chatSend;
  @override
  String get cancel => l10n.chatCancel;
  @override
  String get replyingTo => l10n.chatReplyingTo;
  @override
  String get editingMessage => l10n.chatEditingMessage;
  @override
  String get readOnlyDraft => l10n.chatReadOnlyDraft;
  @override
  String get readOnlyCancelled => l10n.chatReadOnlyCancelled;
  @override
  String get readOnlyGeneric => l10n.chatReadOnlyGeneric;
  @override
  String get empty => l10n.chatEmpty;
  @override
  String get loading => l10n.chatLoading;
  @override
  String get loadError => l10n.chatLoadError;
  @override
  String get offline => l10n.chatOffline;
  @override
  String get connecting => l10n.chatConnecting;
  @override
  String get unreadDivider => l10n.chatUnreadDivider;
  @override
  String get scrollToBottom => l10n.chatScrollToBottom;
  @override
  String get pinnedMessage => l10n.chatPinned;
  @override
  String get actionReply => l10n.chatActionReply;
  @override
  String get actionReact => l10n.chatActionReact;
  @override
  String get actionEdit => l10n.chatActionEdit;
  @override
  String get actionDeleteEveryone => l10n.chatActionDeleteEveryone;
  @override
  String get actionDeleteForMe => l10n.chatActionDeleteForMe;
  @override
  String get actionPin => l10n.chatActionPin;
  @override
  String get actionUnpin => l10n.chatActionUnpin;
  @override
  String get actionCopy => l10n.chatActionCopy;
  @override
  String get confirmDeleteEveryone => l10n.chatConfirmDeleteEveryone;
  @override
  String get confirmDeleteForMe => l10n.chatConfirmDeleteForMe;
  @override
  String get mentionNoResults => l10n.chatMentionNoResults;
  @override
  String get today => l10n.chatToday;
  @override
  String get yesterday => l10n.chatYesterday;

  @override
  String typing(List<String> names) => switch (names.length) {
    0 => '',
    1 => l10n.chatTypingOne(names[0]),
    2 => l10n.chatTypingTwo(names[0], names[1]),
    _ => l10n.chatTypingMany,
  };

  @override
  String charactersLeft(int n) => l10n.chatCharsLeft(localDigits(l10n, '$n'));

  @override
  String dateLabel(DateTime day) => formatJalaliDay(l10n, day);

  @override
  String timeLabel(DateTime t) {
    final local = t.toLocal();
    final hh = local.hour.toString().padLeft(2, '0');
    final mm = local.minute.toString().padLeft(2, '0');
    return localDigits(l10n, '$hh:$mm');
  }

  @override
  String errorText(ChatErrorCode code) => switch (code) {
    ChatErrorCode.invalidMessage => l10n.chatErrInvalidMessage,
    ChatErrorCode.invalidMention => l10n.chatErrInvalidMention,
    ChatErrorCode.chatReadOnly => l10n.chatErrReadOnly,
    ChatErrorCode.notMessageEditor => l10n.chatErrNotEditor,
    ChatErrorCode.notAdmin => l10n.chatErrNotAdmin,
    ChatErrorCode.notFound => l10n.chatErrNotFound,
    ChatErrorCode.senderDeleted => l10n.chatErrSenderDeleted,
    ChatErrorCode.messageDeleted => l10n.chatErrMessageDeleted,
    ChatErrorCode.editWindowClosed => l10n.chatErrEditWindow,
    ChatErrorCode.limitReached => l10n.chatErrLimit,
    ChatErrorCode.rateLimited => l10n.chatErrRate,
    ChatErrorCode.unavailable => l10n.chatErrUnavailable,
    _ => l10n.chatErrGeneric,
  };

  // The kit compares strings objects to decide whether to rebuild.
  @override
  bool operator ==(Object other) =>
      other is AppChatStrings && other.l10n.localeName == l10n.localeName;

  @override
  int get hashCode => l10n.localeName.hashCode;
}
