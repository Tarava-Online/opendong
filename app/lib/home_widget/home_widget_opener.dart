/// Opens the quick expense form for a tapped button of the home screen widget.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/expense_models.dart';
import '../auth/auth_providers.dart';
import '../expenses/quick_expense.dart';
import '../groups/group_providers.dart';
import '../router/app_router.dart';
import 'home_widget_platform.dart';

/// The quick form on screen, if any: a second tap changes its category instead
/// of opening another form over a half-typed one.
class QuickFormSlot {
  void Function(ExpenseCategory? category)? onTap;
}

final quickFormSlotProvider = Provider<QuickFormSlot>((ref) => QuickFormSlot());

/// Waits until the app can show the form: signed in, past the profile gate,
/// groups loaded. Signed out or without a group the tap is dropped, and the
/// normal flow follows.
final homeWidgetOpenerProvider = Provider<void>((ref) {
  final platform = ref.watch(homeWidgetPlatformProvider);
  String? tap;

  void open() {
    final name = tap;
    if (!ref.mounted || name == null) return;
    final auth = ref.read(authControllerProvider);
    if (auth.status == AuthStatus.signedOut) {
      tap = null;
      return;
    }
    if (auth.status != AuthStatus.signedIn || auth.needsProfile) return;
    final groups = ref.read(groupsControllerProvider).groups;
    if (groups == null) return;
    tap = null;
    if (groups.isEmpty) return;
    final category = quickCategory(name);
    final shown = ref.read(quickFormSlotProvider).onTap;
    if (shown != null) return shown(category);
    // On top of whatever is open: nothing half-typed there is lost.
    unawaited(
      ref
          .read(appRouterProvider)
          .push<Object?>(AppRoutes.quickExpense, extra: category),
    );
  }

  // After the change that woke us up has reached everyone, the router first.
  void schedule() => scheduleMicrotask(open);

  ref.listen(
    authControllerProvider.select((auth) => (auth.status, auth.needsProfile)),
    (_, _) => schedule(),
  );
  ref.listen(
    groupsControllerProvider.select((state) => state.groups),
    (_, _) => schedule(),
  );

  Future<void> take() async {
    final taken = await platform.takeTap();
    if (taken == null || !ref.mounted) return;
    tap = taken;
    schedule();
  }

  platform.listen(() => unawaited(take()));
  // The tap that started the app.
  unawaited(take());
});
