/// The fixed texts of the notifications: no names, amounts or ids (ADR-0008).
library;

import '../l10n/gen/app_localizations.dart';
import 'push_message.dart';

String pushBody(AppLocalizations l10n, PushKind kind) => switch (kind) {
  PushKind.bearerRequest => l10n.pushBearerRequestBody,
  PushKind.bearerAccepted => l10n.pushBearerAcceptedBody,
  PushKind.bearerEnded => l10n.pushBearerEndedBody,
  PushKind.bearerAdded => l10n.pushBearerAddedBody,
  PushKind.chatMessage => l10n.pushMessagesBody,
  PushKind.eventFiles => l10n.pushFilesBody,
  PushKind.eventFinalized ||
  PushKind.transferPending ||
  PushKind.transferConfirmed ||
  PushKind.transferRejected => l10n.pushNotificationBody,
};
