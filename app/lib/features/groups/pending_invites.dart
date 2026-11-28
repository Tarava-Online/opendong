import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../profile/profile_widgets.dart';
import 'group_widgets.dart';
import 'open_group.dart';

/// The phone invites waiting for an answer, with accept and decline.
class PendingInvitesList extends ConsumerStatefulWidget {
  const PendingInvitesList({super.key});

  @override
  ConsumerState<PendingInvitesList> createState() => _PendingInvitesListState();
}

class _PendingInvitesListState extends ConsumerState<PendingInvitesList> {
  bool _busy = false;

  Future<void> _answer(PhoneInviteForMe invite, {required bool accept}) async {
    if (_busy) return;
    final controller = ref.read(groupsControllerProvider.notifier);
    final openGroup = groupPageOpener(context);
    setState(() => _busy = true);
    try {
      if (accept) {
        // Also when the redirect has removed this list meanwhile.
        openGroup(await controller.acceptInvite(invite.id));
      } else {
        await controller.declineInvite(invite.id);
      }
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final invites = ref.watch(groupsControllerProvider.select((s) => s.invites));
    final note = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final invite in invites)
          Card(
            key: ValueKey(invite.id),
            margin: EdgeInsets.only(bottom: tokens.spaceSm),
            child: Padding(
              padding: EdgeInsets.all(tokens.spaceLg),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(invite.groupName, style: AppTypography.titleMd),
                  if (invite.invitedBy case final name?)
                    Text(l10n.invitedBy(name), style: note),
                  Text(
                    l10n.expiresOn(formatDay(l10n, invite.expiresAt)),
                    style: note,
                  ),
                  SizedBox(height: tokens.spaceSm),
                  Wrap(
                    spacing: tokens.spaceSm,
                    children: [
                      FilledButton(
                        onPressed: _busy
                            ? null
                            : () => _answer(invite, accept: true),
                        child: Text(l10n.acceptInvite),
                      ),
                      TextButton(
                        onPressed: _busy
                            ? null
                            : () => _answer(invite, accept: false),
                        child: Text(l10n.declineInvite),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
      ],
    );
  }
}

/// The invites of a user who already has a group.
class PendingInvitesScreen extends ConsumerStatefulWidget {
  const PendingInvitesScreen({super.key});

  @override
  ConsumerState<PendingInvitesScreen> createState() =>
      _PendingInvitesScreenState();
}

class _PendingInvitesScreenState extends ConsumerState<PendingInvitesScreen> {
  Future<void> _refresh() =>
      ref.read(groupsControllerProvider.notifier).refreshInvites();

  @override
  void initState() {
    super.initState();
    Future.microtask(() {
      if (mounted) _refresh();
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final none = ref.watch(
      groupsControllerProvider.select((s) => s.invites.isEmpty),
    );
    return Scaffold(
      appBar: AppBar(title: Text(l10n.pendingInvitesTitle)),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: _refresh,
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.all(tokens.pageMargin),
            child: SizedBox(
              width: double.infinity,
              child: none
                  ? Text(l10n.noPendingInvites, textAlign: TextAlign.center)
                  : const PendingInvitesList(),
            ),
          ),
        ),
      ),
    );
  }
}
