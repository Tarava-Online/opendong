import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/ledger_models.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../expenses/expense_format.dart';

/// The two amounts of the home screen, null while unknown.
final homeSummaryProvider =
    Provider.autoDispose<({MyBalance? balance, Fund? fund})>(
      (ref) => (
        balance: ref.watch(myBalanceProvider).value,
        fund: ref.watch(fundProvider).value,
      ),
    );

/// What the caller is owed or owes, and the fund. Only the custodian is told
/// the fund's cash (ADR-0007): everyone else sees the own deposit.
class HomeSummary extends ConsumerWidget {
  const HomeSummary({super.key});

  /// Shown while an amount is unknown: loading, or it could not be fetched.
  static const String _unknown = '—';

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final (:balance, :fund) = ref.watch(homeSummaryProvider);
    final cash = fund?.overview?.cash;
    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Expanded(
            child: _SummaryCard(
              key: const Key('home-balance'),
              title: l10n.yourBalance,
              icon: AppIcons.settlement,
              amount: balance == null
                  ? _unknown
                  : moneyText(l10n, balance.balance.abs()),
              note: balance == null
                  ? ''
                  : balance.balance > 0
                  ? l10n.balanceCredit
                  : balance.balance < 0
                  ? l10n.balanceDebt
                  : l10n.balanceEven,
              background: scheme.primary,
              foreground: scheme.onPrimary,
            ),
          ),
          SizedBox(width: tokens.spaceMd),
          Expanded(
            child: _SummaryCard(
              key: const Key('home-fund'),
              title: cash != null ? l10n.fundCashTitle : l10n.myDepositTitle,
              icon: AppIcons.savings,
              amount: fund == null
                  ? _unknown
                  : moneyText(l10n, cash ?? fund.myDeposit),
              note: fund == null
                  ? ''
                  : cash != null
                  ? l10n.youAreCustodian
                  : l10n.inTheFund,
              background: scheme.surfaceContainer,
              foreground: scheme.onSurface,
            ),
          ),
        ],
      ),
    );
  }
}

class _SummaryCard extends StatelessWidget {
  const _SummaryCard({
    required this.title,
    required this.icon,
    required this.amount,
    required this.note,
    required this.background,
    required this.foreground,
    super.key,
  });

  final String title;
  final IconData icon;
  final String amount;
  final String note;
  final Color background;
  final Color foreground;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Material(
      color: background,
      borderRadius: BorderRadius.circular(tokens.radiusXl),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => context.go(AppRoutes.settlement),
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      title,
                      style: AppTypography.labelSm.copyWith(color: foreground),
                    ),
                  ),
                  Icon(icon, size: 18, color: foreground),
                ],
              ),
              SizedBox(height: tokens.spaceSm),
              // A long amount shrinks whole instead of breaking.
              SizedBox(
                height: MediaQuery.textScalerOf(context).scale(28),
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: AlignmentDirectional.centerStart,
                  child: Text(
                    amount,
                    style: AppTypography.headlineMd.copyWith(
                      color: foreground,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                ),
              ),
              Text(
                note,
                style: AppTypography.bodySm.copyWith(color: foreground),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
