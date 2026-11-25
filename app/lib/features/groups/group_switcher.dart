import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';

/// The current group's name; its menu switches, opens, creates and joins
/// groups. A dot marks pending invites.
class GroupSwitcher extends ConsumerWidget {
  const GroupSwitcher({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final state = ref.watch(groupsControllerProvider);
    final controller = ref.read(groupsControllerProvider.notifier);
    final current = state.current;
    final pending = state.invites.length;

    PopupMenuItem<VoidCallback> item(
      IconData icon,
      String label,
      VoidCallback action,
    ) => PopupMenuItem(
      value: action,
      child: Row(
        children: [
          Icon(icon),
          SizedBox(width: tokens.spaceMd),
          Flexible(child: Text(label, overflow: TextOverflow.ellipsis)),
        ],
      ),
    );

    return PopupMenuButton<VoidCallback>(
      tooltip: l10n.switchGroupTooltip,
      position: PopupMenuPosition.under,
      onOpened: controller.refreshInvites,
      onSelected: (action) => action(),
      itemBuilder: (_) => [
        for (final group in state.groups ?? const [])
          CheckedPopupMenuItem<VoidCallback>(
            checked: group.id == current?.id,
            value: () => controller.select(group.id),
            child: Text(group.name, overflow: TextOverflow.ellipsis),
          ),
        const PopupMenuDivider(),
        item(
          AppIcons.group,
          l10n.openGroup,
          () => context.push(AppRoutes.group),
        ),
        item(
          AppIcons.add,
          l10n.createGroupTitle,
          () => context.push(AppRoutes.groupNew),
        ),
        item(
          AppIcons.key,
          l10n.joinWithCode,
          () => context.push(AppRoutes.groupJoin),
        ),
        item(
          AppIcons.mail,
          pending == 0
              ? l10n.pendingInvitesTitle
              : l10n.pendingInvitesMenu(pending),
          () => context.push(AppRoutes.pendingInvites),
        ),
      ],
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Flexible(
            child: Text(
              current?.name ?? l10n.navEvents,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          Semantics(
            label: pending == 0 ? null : l10n.hasPendingInvites,
            child: Badge(
              isLabelVisible: pending > 0,
              smallSize: tokens.spaceSm,
              child: const Icon(AppIcons.arrowDropDown),
            ),
          ),
        ],
      ),
    );
  }
}
