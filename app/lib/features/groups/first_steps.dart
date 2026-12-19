import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../auth/auth_error_text.dart';

/// What happens right after a NEW account has been made (ADR-0018): the phone
/// invites that wait for its number are accepted one by one, the first group
/// joined is opened with a note, and an account without any invite goes to the
/// start page.
///
/// Everything the screen owns is passed in, because the router has usually
/// removed the sign-in page by the time this runs.
Future<void> runFirstSteps({
  required ProviderContainer container,
  required GoRouter? router,
  required ScaffoldMessengerState messenger,
  required AppLocalizations l10n,
}) async {
  final groups = container.read(groupsControllerProvider.notifier);
  await groups.refresh();

  final joined = <({String id, String name})>[];
  String? stopped;
  // The invites as they were when the list was read; accepting changes it.
  for (final invite in [...container.read(groupsControllerProvider).invites]) {
    try {
      final id = await groups.acceptInvite(invite.id);
      if (id == null) return; // another account has taken over
      joined.add((id: id, name: invite.groupName));
    } on ApiException catch (e) {
      stopped = l10n.uxAuthJoinStopped(
        invite.groupName,
        authErrorText(l10n, e),
      );
      break;
    }
  }

  if (joined.isNotEmpty) {
    // Brings the list in line with the server; the choice below wins.
    await groups.refresh();
    await groups.select(joined.first.id);
  }
  final lines = [
    if (joined.isNotEmpty) l10n.uxAuthJoinedSnack(joined.first.name),
    ?stopped,
  ];
  if (lines.isNotEmpty) {
    messenger.showSnackBar(SnackBar(content: Text(lines.join('\n'))));
  }
  if (joined.isNotEmpty) {
    router?.go(AppRoutes.events);
  } else if (container.read(groupsControllerProvider).hasNoGroup) {
    router?.go(AppRoutes.start);
  }
}
