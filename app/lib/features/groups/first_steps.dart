import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../auth/auth_providers.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../auth/auth_error_text.dart';

/// What happens right after a NEW account has been made (ADR-0018): the phone
/// invites that wait for its number are accepted one by one, the first group
/// joined is opened with a note naming every group joined, and an account
/// without any invite goes to the start page.
///
/// Only the account that was just made may join this way: the signed-in user
/// and the session are captured before anything is read, and the run stops
/// before each accept if either has changed or the invites were not read for
/// that user.
///
/// Everything the screen owns is passed in, because the router has usually
/// removed the sign-in page by the time this runs.
Future<void> runFirstSteps({
  required ProviderContainer container,
  required GoRouter? router,
  required ScaffoldMessengerState messenger,
  required AppLocalizations l10n,
}) async {
  final userId = container.read(authControllerProvider).user?.id;
  final generation = container.read(sessionStoreProvider).generation;
  if (userId == null) return;

  bool sameAccount() {
    final auth = container.read(authControllerProvider);
    return auth.status == AuthStatus.signedIn &&
        auth.user?.id == userId &&
        container.read(sessionStoreProvider).generation == generation;
  }

  final groups = container.read(groupsControllerProvider.notifier);
  await groups.refresh();

  final joined = <({String id, String name})>[];
  String? stopped;
  // The invites as they were when the list was read; accepting changes it.
  final waiting = [...container.read(groupsControllerProvider).invites];
  for (final invite in waiting) {
    if (!sameAccount() || groups.invitesReadFor != userId) return;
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
  if (!sameAccount()) return;

  if (joined.isNotEmpty) {
    // Brings the list in line with the server; the choice below wins.
    await groups.refresh();
    if (!sameAccount()) return;
    await groups.select(joined.first.id);
    // The note names groups of this account only.
    if (!sameAccount()) return;
  }
  final lines = [
    if (joined.isNotEmpty) _joinedNote(l10n, [for (final g in joined) g.name]),
    ?stopped,
  ];
  if (lines.isNotEmpty) {
    // Stays until it is closed: the person may want to leave a group.
    messenger.showSnackBar(
      SnackBar(
        content: Text(lines.join('\n')),
        persist: true,
        showCloseIcon: true,
        action: joined.isEmpty || router == null
            ? null
            : SnackBarAction(
                label: l10n.uxAuthJoinedOpen,
                onPressed: () => router.go(AppRoutes.group),
              ),
      ),
    );
  }
  if (joined.isNotEmpty) {
    router?.go(AppRoutes.events);
  } else if (container.read(groupsControllerProvider).hasNoGroup) {
    router?.go(AppRoutes.start);
  }
}

/// Names the groups joined: one name, "A and B", "A, B and C", or the first
/// two and a count when there are more than three.
String _joinedNote(AppLocalizations l10n, List<String> names) {
  final comma = l10n.localeName == 'fa' ? '، ' : ', ';
  return switch (names.length) {
    1 => l10n.uxAuthJoinedSnack(names.first),
    2 => l10n.uxAuthJoinedMany(l10n.uxAuthJoinedAnd(names[0], names[1])),
    3 => l10n.uxAuthJoinedMany(
      l10n.uxAuthJoinedAnd(names.take(2).join(comma), names[2]),
    ),
    _ => l10n.uxAuthJoinedMore(names[0], names[1], names.length - 2),
  };
}
