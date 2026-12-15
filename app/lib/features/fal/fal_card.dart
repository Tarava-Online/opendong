import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';

import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';

/// On the group screen: opens the Hafez fal. The colours are the theme's, so
/// a seasonal skin dresses it without any code here. The screen itself shows
/// the closed state, so the card is always there.
class FalCard extends StatelessWidget {
  const FalCard({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.only(bottom: tokens.spaceMd),
      child: Card(
        key: const Key('fal-card'),
        color: scheme.secondaryContainer,
        clipBehavior: Clip.antiAlias,
        child: ListTile(
          iconColor: scheme.onSecondaryContainer,
          textColor: scheme.onSecondaryContainer,
          leading: const Icon(AppIcons.events),
          title: Text(l10n.falCardTitle),
          subtitle: Text(l10n.falCardBody),
          trailing: const Icon(AppIcons.chevron),
          onTap: () => context.push(AppRoutes.groupFal),
        ),
      ),
    );
  }
}
