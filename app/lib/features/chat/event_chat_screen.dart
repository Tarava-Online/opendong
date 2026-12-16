import 'package:chat_kit/chat_kit.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../billing/billing_providers.dart';
import '../../billing/gift_providers.dart';
import '../../chat/chat_providers.dart';
import '../../chat/chat_strings.dart';
import '../../chat/chat_theme.dart';
import '../../core/jalali_format.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../push/push_message.dart';
import '../../push/push_platform.dart';
import '../../theme/app_tokens.dart';
import '../../router/app_router.dart';
import '../../theme/app_typography.dart';
import 'chat_gate.dart';

/// The chat of one event (Stitch screen "Event Chat"): a header with the event
/// name and the member count, and the kit's [ChatView].
///
/// The server decides who may read: without access the kit shows only its
/// generic "not found" text, never anything about the event or its members.
class EventChatScreen extends ConsumerStatefulWidget {
  const EventChatScreen({
    required this.eventId,
    this.title,
    this.onOpenPurchase,
    this.onOpenGift,
    super.key,
  });

  /// Opens the purchase screen; the router's billing page when null.
  final VoidCallback? onOpenPurchase;

  /// Opens the gift code screen; the router's page when null.
  final VoidCallback? onOpenGift;

  final String eventId;

  /// The event's name, when the caller already has it.
  final String? title;

  @override
  ConsumerState<EventChatScreen> createState() => _EventChatScreenState();

  static Future<void> _showPrivacy(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final items = [
      l10n.chatPrivacy1,
      l10n.chatPrivacy2,
      l10n.chatPrivacy3,
      l10n.chatPrivacy4,
      l10n.chatPrivacy5,
      l10n.chatPrivacy6,
      l10n.chatPrivacy7,
      l10n.chatPrivacy8,
      l10n.chatPrivacy9,
    ];
    return showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(l10n.chatPrivacyTitle),
        content: SingleChildScrollView(
          key: const Key('chat-privacy-text'),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final (i, text) in items.indexed)
                Padding(
                  padding: EdgeInsets.only(bottom: tokens.spaceSm),
                  child: Text(
                    '${localDigits(l10n, '${i + 1}')}. $text',
                    style: AppTypography.bodyMd,
                  ),
                ),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: Text(l10n.chatPrivacyClose),
          ),
        ],
      ),
    );
  }
}

class _EventChatScreenState extends ConsumerState<EventChatScreen>
    with WidgetsBindingObserver {
  /// The purchase screen opens by itself once per visit, never again after
  /// the user comes back to read the chat.
  bool _offered = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _dismissNotification();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // One may have arrived while the app was away with the chat open.
    if (state == AppLifecycleState.resumed) _dismissNotification();
  }

  void _dismissNotification() => dismissPushNotification(
    ref.read(pushPlatformProvider),
    PushCategory.messages,
  );

  void _openPurchase() {
    final open = widget.onOpenPurchase;
    if (open != null) {
      open();
    } else {
      context.push(AppRoutes.profileBilling);
    }
  }

  void _openGift() {
    final open = widget.onOpenGift;
    if (open != null) {
      open();
    } else {
      context.push(AppRoutes.groupGift);
    }
  }

  void _autoOpenPurchase() {
    if (_offered || !mounted) return;
    if (!(ModalRoute.of(context)?.isCurrent ?? true)) return;
    _offered = true;
    _openPurchase();
  }

  @override
  Widget build(BuildContext context) {
    final eventId = widget.eventId;
    final title = widget.title;
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
    // A purchase that completes (the entitlements refresh) opens the chat
    // without leaving the screen.
    ref.listen(entitlementsProvider.select((e) => e.chatActive), (was, now) {
      if (now && was == false && groupId != null) {
        ref
            .read(chatControllerProvider(eventConversation(groupId, eventId)))
            ?.reload();
      }
    });
    // So does a gift that starts. `false` first: an answer that arrives while
    // the chat itself is loading is not a change.
    if (groupId != null) {
      ref.listen(
        groupGiftProvider(groupId).select(
          (s) => s.hasValue ? s.requireValue.running != null : null,
        ),
        (was, now) {
          if (was == false && now == true) {
            ref
                .read(
                  chatControllerProvider(eventConversation(groupId, eventId)),
                )
                ?.reload();
          }
        },
      );
    }
    final controller = groupId == null
        ? null
        : ref.watch(
            chatControllerProvider(eventConversation(groupId, eventId)),
          );
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 0,
        title: controller == null
            ? Text(l10n.chatTile, style: AppTypography.titleMd)
            : ListenableBuilder(
                listenable: controller,
                builder: (context, _) {
                  // Without access the header says nothing about the event.
                  final lost = controller.phase == ChatPhase.lostAccess;
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        lost ? l10n.chatTile : title ?? l10n.chatTile,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: AppTypography.titleMd,
                      ),
                      if (!lost && controller.members.isNotEmpty)
                        Text(
                          l10n.chatMembersSubtitle(
                            localDigits(l10n, '${controller.members.length}'),
                          ),
                          key: const Key('chat-members-subtitle'),
                          style: AppTypography.bodySm.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                    ],
                  );
                },
              ),
        actions: [
          IconButton(
            key: const Key('chat-privacy'),
            tooltip: l10n.chatPrivacyTooltip,
            icon: const Icon(Icons.info_outline),
            onPressed: () => EventChatScreen._showPrivacy(context),
          ),
        ],
      ),
      body: SafeArea(
        child: controller == null
            ? const SizedBox.shrink()
            : ChatView(
                controller: controller,
                strings: AppChatStrings(l10n),
                readOnlyBuilder: (context, reason) => !isMoneyReason(reason)
                    ? null
                    : ChatGate(
                        eventId: eventId,
                        reason: reason!,
                        onOpenPurchase: _openPurchase,
                        onAutoOpen: _autoOpenPurchase,
                        onOpenGift: _openGift,
                      ),
                theme: buildChatTheme(theme),
              ),
      ),
    );
  }
}
