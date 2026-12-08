import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../billing/billing_api.dart';
import '../../billing/billing_client.dart';
import '../../billing/billing_providers.dart';
import '../../billing/price_text.dart';
import '../../billing/purchase_controller.dart';
import '../../core/jalali_format.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../profile/privacy_link.dart';

/// The paid modules (ADR-0011): what each one gives, what the store charges
/// (the store's own text, nothing hard-coded) and the way to buy it. There is
/// no link to any other way of paying.
class PurchaseScreen extends ConsumerStatefulWidget {
  const PurchaseScreen({super.key});

  @override
  ConsumerState<PurchaseScreen> createState() => _PurchaseScreenState();
}

class _PurchaseScreenState extends ConsumerState<PurchaseScreen> {
  @override
  void initState() {
    super.initState();
    Future.microtask(() {
      if (mounted) ref.read(purchaseControllerProvider.notifier).open();
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final purchase = ref.watch(purchaseControllerProvider);
    final entitlements = ref.watch(entitlementsProvider);
    final controller = ref.read(purchaseControllerProvider.notifier);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.billingTitle)),
      body: ListView(
        padding: EdgeInsets.all(tokens.pageMargin),
        children: [
          Text(l10n.billingIntro, style: AppTypography.bodyMd),
          SizedBox(height: tokens.spaceLg),
          _PhaseBanner(state: purchase, onRetry: controller.retry),
          ..._catalog(context, purchase, entitlements, controller),
          SizedBox(height: tokens.spaceLg),
          const PrivacyLinkButton(),
        ],
      ),
    );
  }

  List<Widget> _catalog(
    BuildContext context,
    PurchaseState purchase,
    Entitlements entitlements,
    PurchaseController controller,
  ) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    switch (purchase.catalog) {
      case CatalogStatus.loading:
        return const [Center(child: CircularProgressIndicator())];
      case CatalogStatus.unavailable:
        return [Text(l10n.billingUnavailable, style: AppTypography.bodyMd)];
      case CatalogStatus.failed:
        return [
          Text(l10n.billingLoadFailed, style: AppTypography.bodyMd),
          SizedBox(height: tokens.spaceSm),
          OutlinedButton(
            onPressed: controller.open,
            child: Text(l10n.billingRetry),
          ),
        ];
      case CatalogStatus.ready:
        // A module that is not on sale is shown only to who has it.
        final chat =
            purchase.details.containsKey(BillingSku.chatUnlock) ||
            entitlements.chatActive;
        final media =
            BillingSku.mediaPlans.any(purchase.details.containsKey) ||
            entitlements.mediaActive;
        return [
          if (chat)
            _ChatCard(
              detail: purchase.details[BillingSku.chatUnlock],
              active: entitlements.chatActive,
              busy: purchase.busy,
              onBuy: () => controller.buy(BillingSku.chatUnlock),
            ),
          if (chat && media) SizedBox(height: tokens.spaceMd),
          if (media)
            _MediaCard(
              details: purchase.details,
              entitlements: entitlements,
              // One media subscription at a time: while one is active (or the
              // store reports one) no other plan is offered.
              plansLocked: entitlements.mediaActive || purchase.storeHasMedia,
              busy: purchase.busy,
              onBuy: controller.buy,
            ),
        ];
    }
  }
}

class _PhaseBanner extends StatelessWidget {
  const _PhaseBanner({required this.state, required this.onRetry});

  final PurchaseState state;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final (text, retry, error) = switch (state.phase) {
      PurchasePhase.idle || PurchasePhase.working => (null, false, false),
      PurchasePhase.done => (l10n.billingDone, false, false),
      PurchasePhase.cancelled => (l10n.billingCancelled, false, false),
      PurchasePhase.pending => (l10n.billingPending, true, false),
      PurchasePhase.conflict => (l10n.billingErrorOtherAccount, false, true),
      PurchasePhase.rejected => (l10n.billingErrorRejected, false, true),
      PurchasePhase.failed => (
        state.error == null || state.error == ApiErrorCode.unknown
            ? l10n.billingErrorFailed
            : authErrorText(l10n, ApiException(state.error!)),
        false,
        true,
      ),
    };
    if (state.busy) {
      return const Padding(
        padding: EdgeInsets.only(bottom: 12),
        child: LinearProgressIndicator(),
      );
    }
    if (text == null) return const SizedBox.shrink();
    return Padding(
      padding: EdgeInsets.only(bottom: tokens.spaceLg),
      child: Card(
        color: error ? scheme.errorContainer : scheme.secondaryContainer,
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceMd),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                text,
                style: AppTypography.bodyMd.copyWith(
                  color: error
                      ? scheme.onErrorContainer
                      : scheme.onSecondaryContainer,
                ),
              ),
              if (retry)
                Align(
                  alignment: AlignmentDirectional.centerEnd,
                  child: TextButton(
                    onPressed: onRetry,
                    child: Text(l10n.billingRetry),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _ChatCard extends StatelessWidget {
  const _ChatCard({
    required this.detail,
    required this.active,
    required this.busy,
    required this.onBuy,
  });

  final SkuDetail? detail;
  final bool active;
  final bool busy;
  final VoidCallback onBuy;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Card(
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(l10n.billingChatTitle, style: AppTypography.titleMd),
            SizedBox(height: tokens.spaceSm),
            Text(l10n.billingChatBody, style: AppTypography.bodyMd),
            SizedBox(height: tokens.spaceMd),
            if (active)
              Text(l10n.billingActive, style: AppTypography.labelLg)
            else if (detail != null)
              FilledButton(
                onPressed: busy ? null : onBuy,
                child: Text(l10n.billingBuy(detail!.price)),
              ),
          ],
        ),
      ),
    );
  }
}

class _MediaCard extends StatelessWidget {
  const _MediaCard({
    required this.details,
    required this.entitlements,
    required this.plansLocked,
    required this.busy,
    required this.onBuy,
  });

  final Map<String, SkuDetail> details;
  final Entitlements entitlements;
  final bool plansLocked;
  final bool busy;
  final void Function(String sku) onBuy;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final until = entitlements.mediaValidUntil;
    final base = details[BillingSku.media30]?.price;
    return Card(
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(l10n.billingMediaTitle, style: AppTypography.titleMd),
            SizedBox(height: tokens.spaceSm),
            Text(l10n.billingMediaBody, style: AppTypography.bodyMd),
            if (entitlements.mediaActive) ...[
              SizedBox(height: tokens.spaceSm),
              Text(
                until == null
                    ? l10n.billingActive
                    : l10n.billingActiveUntil(
                        formatJalaliDay(l10n, until.toLocal()),
                      ),
                style: AppTypography.labelLg,
              ),
            ],
            if (!plansLocked)
              for (final sku in BillingSku.mediaPlans)
                if (details[sku] case final detail?)
                _PlanTile(
                  sku: sku,
                  detail: detail,
                  base30Price: base,
                  busy: busy,
                  onBuy: () => onBuy(sku),
                ),
          ],
        ),
      ),
    );
  }
}

class _PlanTile extends StatelessWidget {
  const _PlanTile({
    required this.sku,
    required this.detail,
    required this.base30Price,
    required this.busy,
    required this.onBuy,
  });

  final String sku;
  final SkuDetail detail;
  final String? base30Price;
  final bool busy;
  final VoidCallback onBuy;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final days = BillingSku.periodDays(sku)!;
    final per30 = days == 30 ? null : pricePer30Days(detail.price, days);
    final saving = days == 30 || base30Price == null
        ? null
        : savingPercent(base30Price!, detail.price, days);
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(l10n.billingPlanDays(days), style: AppTypography.titleMd),
          if (per30 != null)
            Text(
              [
                l10n.billingPer30(per30),
                if (saving != null) l10n.billingSaving(saving),
              ].join('\n'),
              style: AppTypography.bodySm,
            ),
          const SizedBox(height: 4),
          FilledButton(
            onPressed: busy ? null : onBuy,
            child: Text(l10n.billingBuy(detail.price)),
          ),
        ],
      ),
    );
  }
}
