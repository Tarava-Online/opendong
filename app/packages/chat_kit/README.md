# chat_kit

Reusable Flutter chat package (ADR-0010, phase 1): models, sync engine, persisted
outbox, WebSocket client and widgets. It imports nothing from the host app and
talks to the outside only through abstractions. Planned licence: Apache-2.0
(ADR-0010 "Reuse and licence", still the owner's decision; no `LICENSE` file yet).

State management is a plain `ChangeNotifier` per conversation. There is no
Riverpod, Provider or Dio here.

## What the host supplies

| Abstraction | Purpose |
| --- | --- |
| `ChatTransport` | every REST operation of `contract/openapi.yaml` (tag `chat`), plus `socketTicket()`. Map HTTP errors to `ChatFailure(status, code, retryAfter)` and no network to `ChatFailure.offline()`. Refresh tokens inside. |
| `ChatSocketFactory` / `ChatSocket` | the WebSocket. `WebSocketChannelFactory(Uri)` is the default (on `web_socket_channel`, BSD-3-Clause). No credentials in the URL; the ticket goes in the first frame. |
| `ChatAuth` | current user id, `sessionEnded` stream, `refresh()` (used after close code 4401). |
| `ChatClock` | `now()` and `timer()`; `SystemChatClock` by default, `FakeChatClock` in `testing.dart`. |
| `ChatStrings` | all visible text. `DefaultChatStrings` is English; subclass it for Persian and your date format. |
| `ChatTheme` | colours, radii, text styles. `ChatTheme.fromTheme(ThemeData)` is the default. Put a `ChatKitScope` above the chat, or pass `strings`/`theme` to `ChatView`. |
| `ChatStore` | persisted cache and outbox. `MemoryChatStore` ships; a SQL store implements `apply(ref, batch)` in one transaction. |
| `ChatCacheEvictor` | called with a message id when a tombstone or a hide removes a message (delete cached image files). No-op by default. |

## Use

```dart
final sockets = ChatSocketManager(
    transport: transport, factory: WebSocketChannelFactory(wsUri), auth: auth);
final chat = ChatController(
    ref: const ConversationRef(tenantId: groupId, kind: 'event', subjectId: eventId),
    transport: transport, store: store, auth: auth, sockets: sockets);
await chat.open();
// ...
ChatView(controller: chat, strings: const MyPersianStrings());
// when leaving: chat.dispose()
```

`sockets.setForeground(false)` when the app goes to the background (the socket is
open only in the foreground). On logout call `store.wipeAll()` (a controller does it
itself when `auth.sessionEnded` fires). The host calls `store.conversationsWithOutbox()`
at start-up to resume queued messages.

## What is inside

- `ChatController`: first load (state + newest page, `synced_rev = min`), catch-up with
  `changes`, socket frames (ordering, 1 s gap buffer, `ack`/`ping` heads), every item of
  the ADR section "Sync rules for clients", optimistic send with persisted outbox
  (backoff 1, 2, 4, 8, 16, 30 s with jitter, `Retry-After`, failed state, retry with a
  new id when the reply target is gone), ticks (pending / failed / sent / seen, never taken
  back), edit (48 h from the clock), delete for everyone / for me, reactions (12 keys,
  3 per user), pin, debounced mark-read, typing (1 per 3 s, shown for `ttl`), unread count
  and divider.
- `ChatSocketManager`: ticket, `auth`, `sub`, reconnect with backoff and jitter, close codes
  (4401, 4403, 4409, 4429, 1009, 1012, 1013, 4400), 60 s silence watchdog, foreground only.
- `TextOffsets`: the only place where UTF-16 indexes and code points are converted
  (mentions are `{user_id, offset, length}` in code points).
- Widgets: `ChatView`, `ChatMessageBubble`, `ChatOutboxBubble`, `ChatComposer` (+
  `ChatComposerController` with mention tracking), `ChatPinnedBar`, `ChatTypingIndicator`,
  `ChatConnectionBanner`, `showChatMessageActions`. Phase 2 (images): `ChatComposer.attachmentSlot`
  renders nothing yet.

## Privacy

No message body, name or draft is logged or printed. A tombstone or a hide removes the
text from memory and from the store (including reply previews and the pin); the store
contract suite proves it for every implementation.

## Testing a store

```dart
import 'package:chat_kit/testing.dart';
void main() => chatStoreContractTests(() async => MyStore.inMemory(),
    reopen: (previous) async => MyStore.reopen(previous));
```

`flutter analyze` and `flutter test` run inside this directory.
