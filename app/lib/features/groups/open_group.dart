import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../groups/group_providers.dart';
import '../../router/app_router.dart';

/// Opens the page of a group just entered, on top of the events tab, so that
/// Back leads to the events.
///
/// Call this before the request that enters the group, and the result after
/// it: from the start screen the router redirects as soon as the first group
/// exists, which disposes the form while the request is still finishing.
///
/// Nothing happens for null, or when that group is no longer the current one
/// (signed out meanwhile).
void Function(String? groupId) groupPageOpener(BuildContext context) {
  final router = GoRouter.of(context);
  final container = ProviderScope.containerOf(context, listen: false);
  return (groupId) {
    if (groupId == null) return;
    if (container.read(currentGroupProvider)?.id != groupId) return;
    router.go(AppRoutes.events);
    router.push(AppRoutes.group);
  };
}
