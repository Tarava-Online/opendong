import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../billing/billing_client.dart';
import '../../billing/billing_providers.dart';
import '../../billing/gift_providers.dart';
import '../../billing/purchase_controller.dart';
import '../../events/event_providers.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';

/// The store's own price text of the chat product, or null when the store
/// cannot say (no billing in this build, store missing, offline). Never a
/// price the app wrote itself (ADR-0011).
final chatUnlockPriceProvider = FutureProvider.autoDispose<String?>((
  ref,
) async {
  final client = ref.read(billingClientProvider);
  if (!client.supported) return null;
  try {
    await client.connect();
    final details = await client.skuDetails([BillingSku.chatUnlock]);
    for (final d in details) {
      if (d.sku == BillingSku.chatUnlock) return d.price;
    }
    return null;
  } on BillingException {
    return null;
  } finally {
    try {
      await client.disconnect();
    } on Object {
      // Nothing to do: the connection is gone either way.
    }
  }
});

/// Whether the signed-in user is the organizer of event [eventId]: true,
/// false, or null when it is not known (the event could not be read). Only the
/// organizer's purchase unlocks a locked chat (ADR-0011).
final chatOrganizerProvider = FutureProvider.autoDispose.family<bool?, String>((
  ref,
  eventId,
) async {
  final group = ref.watch(currentGroupProvider);
  if (group == null) return null;
  try {
    final event = await ref.read(eventsApiProvider).event(group.id, eventId);
    return event.organizerPersonId == group.myPersonId;
  } on ApiException {
    return null;
  }
});

/// Reasons the kit already words itself: they are not about money.
bool isMoneyReason(String? reason) =>
    reason != null && reason != 'draft' && reason != 'cancelled';

/// What replaces the composer when the server says the chat is read-only for
/// money reasons. `not_paid` (the chat is unlocked, this account has not
/// bought it) and `locked` (nobody paid) are handled; any reason the app does
/// not know is read as `locked`, read-only.
class ChatGate extends ConsumerWidget {
  const ChatGate({
    required this.eventId,
    required this.reason,
    required this.onOpenPurchase,
    this.onAutoOpen,
    this.onOpenGift,
    super.key,
  });

  final String eventId;
  final String reason;
  final VoidCallback onOpenPurchase;

  /// Called after a frame in which this user may buy; the screen decides
  /// whether to open the purchase screen by itself.
  final VoidCallback? onAutoOpen;

  /// Opens the gift code screen. Any member may use a code, so it does not
  /// depend on who may buy.
  final VoidCallback? onOpenGift;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final supported = ref.watch(billingClientProvider).supported;
    final notPaid = reason == 'not_paid';
    // Members never buy to unlock a locked chat: only the organizer does.
    final organizer = notPaid
        ? null
        : ref.watch(chatOrganizerProvider(eventId)).value;
    final mayBuy = notPaid || organizer == true;
    final phase = ref.watch(purchaseControllerProvider.select((s) => s.phase));
    final checking = phase == PurchasePhase.pending;

    final entitlements = ref.watch(entitlementsProvider);
    final auto = onAutoOpen;
    if (auto != null &&
        mayBuy &&
        supported &&
        !checking &&
        entitlements.loaded &&
        !entitlements.chatActive) {
      WidgetsBinding.instance.addPostFrameCallback((_) => auto());
    }

    final body = !supported
        ? l10n.chatGateNeedsBazaar
        : notPaid
        ? l10n.chatGateNotPaidBody
        : organizer == true
        ? l10n.chatGateOrganizerBody
        : l10n.chatGateMemberBody;
    final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
    final giftEntry =
        onOpenGift != null &&
        groupId != null &&
        ref.watch(giftEntryProvider(groupId));
    final price = mayBuy && supported
        ? ref.watch(chatUnlockPriceProvider).value
        : null;

    return Container(
      key: const Key('chat-gate'),
      width: double.infinity,
      color: scheme.secondaryContainer,
      padding: EdgeInsets.all(tokens.spaceMd),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                Icons.lock_outline,
                size: 18,
                color: scheme.onSecondaryContainer,
              ),
              SizedBox(width: tokens.spaceSm),
              Expanded(
                child: Text(
                  notPaid ? l10n.chatReadOnlyGeneric : l10n.chatGateTitle,
                  style: AppTypography.labelLg.copyWith(
                    color: scheme.onSecondaryContainer,
                  ),
                ),
              ),
            ],
          ),
          SizedBox(height: tokens.spaceSm),
          Text(
            checking && mayBuy ? l10n.chatGateChecking : body,
            key: const Key('chat-gate-text'),
            style: AppTypography.bodyMd.copyWith(
              color: scheme.onSecondaryContainer,
            ),
          ),
          if (mayBuy && supported) ...[
            SizedBox(height: tokens.spaceSm),
            if (checking)
              Align(
                alignment: AlignmentDirectional.centerEnd,
                child: TextButton(
                  key: const Key('chat-gate-check'),
                  onPressed: () =>
                      ref.read(purchaseControllerProvider.notifier).retry(),
                  child: Text(l10n.chatGateCheckAgain),
                ),
              )
            else
              FilledButton(
                key: const Key('chat-gate-unlock'),
                onPressed: onOpenPurchase,
                child: Text(
                  price == null
                      ? l10n.chatGateUnlock
                      : l10n.chatGateUnlockPrice(price),
                ),
              ),
          ],
          if (giftEntry) ...[
            SizedBox(height: tokens.spaceSm),
            OutlinedButton.icon(
              key: const Key('chat-gate-gift'),
              onPressed: onOpenGift,
              icon: const Icon(AppIcons.gift),
              label: Text(l10n.giftCodeAction),
            ),
          ],
        ],
      ),
    );
  }
}
