import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'pending_invites.dart';

/// What a user without a group sees: accept an invite, create or join one. The
/// profile stays reachable (log out, delete the account).
class StartScreen extends ConsumerWidget {
  const StartScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final hasInvites = ref.watch(
      groupsControllerProvider.select((s) => s.invites.isNotEmpty),
    );
    return Scaffold(
      appBar: AppBar(
        title: Text(l10n.startTitle),
        actions: [
          IconButton(
            tooltip: l10n.navProfile,
            icon: const Icon(AppIcons.profile),
            onPressed: () => context.go(AppRoutes.profile),
          ),
        ],
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: ref.read(groupsControllerProvider.notifier).refresh,
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.all(tokens.pageMargin),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // Waiting invites first, then the code, and only last a new
                // group: somebody has most likely made one already.
                if (hasInvites) ...[
                  Text(l10n.pendingInvitesTitle, style: AppTypography.titleMd),
                  SizedBox(height: tokens.spaceSm),
                  const PendingInvitesList(),
                  SizedBox(height: tokens.spaceLg),
                ],
                FilledButton.icon(
                  style: FilledButton.styleFrom(
                    minimumSize: const Size.fromHeight(56),
                  ),
                  onPressed: () => context.push(AppRoutes.groupJoin),
                  icon: const Icon(AppIcons.key),
                  label: Text(l10n.uxAuthHaveCode),
                ),
                SizedBox(height: tokens.spaceMd),
                Text(
                  l10n.uxAuthStartIntro,
                  style: AppTypography.bodyMd.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
                SizedBox(height: tokens.spaceLg),
                OutlinedButton(
                  onPressed: () => context.push(AppRoutes.groupNew),
                  child: Text(l10n.uxAuthNewGroup),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
