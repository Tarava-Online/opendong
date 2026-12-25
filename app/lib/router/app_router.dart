import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../api/expense_models.dart';
import '../auth/auth_providers.dart';
import '../features/auth/email_setup_screen.dart';
import '../features/auth/login_screen.dart';
import '../features/auth/profile_gate_screen.dart';
import '../features/auth/recover_confirm_screen.dart';
import '../features/auth/recover_request_screen.dart';
import '../features/chat/event_chat_screen.dart';
import '../features/events/event_files_screen.dart';
import '../features/events/event_form_screen.dart';
import '../features/events/event_hub_screen.dart';
import '../features/events/events_screen.dart';
import '../features/expenses/quick_expense_screen.dart';
import '../features/fal/fal_screen.dart';
import '../features/fal/iraj_fal_screen.dart';
import '../features/games/games_home_screen.dart';
import '../features/games/room_screen.dart';
import '../features/groups/create_group.dart';
import '../features/groups/gift_screen.dart';
import '../features/groups/group_screen.dart';
import '../features/groups/invites_screen.dart';
import '../features/groups/join_screen.dart';
import '../features/groups/pending_invites.dart';
import '../features/groups/start_screen.dart';
import '../groups/group_providers.dart';
import '../features/billing/purchase_screen.dart';
import '../features/profile/delete_account_screen.dart';
import '../features/profile/profile_edit_screen.dart';
import '../features/profile/profile_screen.dart';
import '../features/profile/security_screen.dart';
import '../features/profile/sessions_screen.dart';
import '../features/settlement/settlement_screen.dart';
import '../features/splash/splash_screen.dart';
import '../shell/app_shell.dart';

abstract final class AppRoutes {
  static const events = '/events';
  static const settlement = '/settlement';
  static const profile = '/profile';
  static const profileEdit = '/profile/edit';
  static const profileSecurity = '/profile/security';
  static const profileEmail = '/profile/email';
  static const profileSessions = '/profile/sessions';
  static const profileDelete = '/profile/delete';
  static const profileBilling = '/profile/billing';
  static const splash = '/splash';
  static const login = '/login';
  static const signup = '/signup';
  static const recover = '/recover';
  static const recoverConfirm = '/recover/confirm';
  static const profileGate = '/profile-loading';

  static const start = '/start';
  static const group = '/group';
  static const groupInvites = '/group/invites';
  static const groupGift = '/group/gift';
  static const groupFal = '/group/fal';
  static const groupFalIraj = '/group/fal/iraj';
  static const groupGames = '/group/games';
  static String groupGame(String roomId) =>
      '$groupGames/${Uri.encodeComponent(roomId)}';
  static const groupNew = '/groups/new';
  static const groupJoin = '/groups/join';
  static const pendingInvites = '/groups/invites';
  static const eventNew = '/events/new';

  /// The short form behind the home screen widget; the category travels in
  /// `extra`.
  static const quickExpense = '/quick-expense';
  static String event(String id) => '/events/${Uri.encodeComponent(id)}';
  static String eventChat(String id) => '${event(id)}/chat';
  static String eventFiles(String id) => '${event(id)}/files';

  static const _signedOutRoutes = {login, signup, recover, recoverConfirm};

  /// Where an [AuthState] sends a request for [location]; null = stay.
  /// [hasNoGroup] is true once the user is known to belong to no group.
  static String? redirectFor(
    AuthState auth,
    String location, {
    bool hasNoGroup = false,
  }) {
    switch (auth.status) {
      case AuthStatus.unknown:
        return location == splash ? null : splash;
      case AuthStatus.signedOut:
        return _signedOutRoutes.contains(location) ? null : login;
      case AuthStatus.signedIn:
        // The shell opens once the profile is known.
        if (auth.needsProfile) {
          return location == profileGate ? null : profileGate;
        }
        // The email is optional (ADR-0018) and nothing asks for it: no gate,
        // no reminder, no link to its page.
        final isAuthRoute =
            _signedOutRoutes.contains(location) ||
            location == splash ||
            location == profileGate;
        if (hasNoGroup) {
          // Without a group: the start screen, its two forms, or the account.
          final allowed =
              location == start ||
              location == groupNew ||
              location == groupJoin ||
              location == profile ||
              location.startsWith('$profile/');
          return allowed ? null : start;
        }
        return isAuthRoute || location == start ? events : null;
    }
  }
}

final appRouterProvider = Provider<GoRouter>((ref) {
  final authChanged = ValueNotifier<int>(0);
  // Only what the redirect reads. Refreshing on every profile edit would race
  // with a screen closing itself and bring it back.
  ref.listen(
    authControllerProvider.select(
      (auth) => (auth.status, auth.needsProfile),
    ),
    (_, _) => authChanged.value++,
  );
  ref.listen(
    groupsControllerProvider.select((groups) => groups.hasNoGroup),
    (_, _) => authChanged.value++,
  );
  // The group screens work on the current group.
  String? needsGroup(BuildContext context, GoRouterState state) =>
      ref.read(currentGroupProvider) == null ? AppRoutes.events : null;
  // Profile sub-screens cover the shell: leaving one disposes it, which also
  // lifts its screenshot protection.
  final rootKey = GlobalKey<NavigatorState>();
  GoRoute fullScreen(String path, Widget screen) => GoRoute(
    path: path,
    parentNavigatorKey: rootKey,
    builder: (context, state) => screen,
  );
  final router = GoRouter(
    navigatorKey: rootKey,
    initialLocation: AppRoutes.events,
    refreshListenable: authChanged,
    redirect: (context, state) => AppRoutes.redirectFor(
      ref.read(authControllerProvider),
      state.uri.path,
      hasNoGroup: ref.read(groupsControllerProvider).hasNoGroup,
    ),
    routes: [
      GoRoute(
        path: AppRoutes.start,
        builder: (context, state) => const StartScreen(),
      ),
      GoRoute(
        path: AppRoutes.groupNew,
        builder: (context, state) => const CreateGroupScreen(),
      ),
      GoRoute(
        path: AppRoutes.groupJoin,
        builder: (context, state) => const JoinGroupScreen(),
      ),
      GoRoute(
        path: AppRoutes.pendingInvites,
        builder: (context, state) => const PendingInvitesScreen(),
      ),
      GoRoute(
        path: AppRoutes.group,
        redirect: needsGroup,
        builder: (context, state) => const GroupScreen(),
      ),
      GoRoute(
        path: AppRoutes.groupInvites,
        redirect: needsGroup,
        builder: (context, state) => const InvitesScreen(),
      ),
      GoRoute(
        path: AppRoutes.groupGift,
        redirect: needsGroup,
        builder: (context, state) => const GiftScreen(),
      ),
      GoRoute(
        path: AppRoutes.groupFal,
        redirect: needsGroup,
        builder: (context, state) => const FalScreen(),
      ),
      GoRoute(
        path: AppRoutes.groupFalIraj,
        redirect: needsGroup,
        builder: (context, state) => const IrajFalScreen(),
      ),
      GoRoute(
        path: AppRoutes.groupGames,
        redirect: needsGroup,
        builder: (context, state) => const GamesHomeScreen(),
      ),
      GoRoute(
        path: '${AppRoutes.groupGames}/:roomId',
        redirect: needsGroup,
        builder: (context, state) =>
            RoomScreen(roomId: state.pathParameters['roomId']!),
      ),
      // `new` before the id pattern, which would match it too.
      GoRoute(
        path: AppRoutes.eventNew,
        redirect: needsGroup,
        builder: (context, state) => const EventFormScreen(),
      ),
      GoRoute(
        path: '${AppRoutes.events}/:eventId',
        redirect: needsGroup,
        builder: (context, state) =>
            EventHubScreen(eventId: state.pathParameters['eventId']!),
      ),
      GoRoute(
        path: '${AppRoutes.events}/:eventId/chat',
        redirect: needsGroup,
        builder: (context, state) => EventChatScreen(
          eventId: state.pathParameters['eventId']!,
          // The event's name, passed by the hub; absent after a deep link.
          title: state.extra is String ? state.extra! as String : null,
        ),
      ),
      // For a tapped notification; the hub opens the gallery itself.
      GoRoute(
        path: '${AppRoutes.events}/:eventId/files',
        // The group travels in `extra`: the screen stays with it.
        redirect: (context, state) => state.extra is String
            ? needsGroup(context, state)
            : AppRoutes.events,
        builder: (context, state) => EventFilesScreen(
          groupId: state.extra! as String,
          eventId: state.pathParameters['eventId']!,
        ),
      ),
      GoRoute(
        path: AppRoutes.quickExpense,
        redirect: needsGroup,
        builder: (context, state) => QuickExpenseScreen(
          category: state.extra is ExpenseCategory
              ? state.extra! as ExpenseCategory
              : null,
        ),
      ),
      GoRoute(
        path: AppRoutes.splash,
        builder: (context, state) => const SplashScreen(),
      ),
      GoRoute(
        path: AppRoutes.profileGate,
        builder: (context, state) => const ProfileGateScreen(),
      ),
      GoRoute(
        path: AppRoutes.login,
        builder: (context, state) => const LoginScreen(),
      ),
      // One page for both (ADR-0018): the old address leads there.
      GoRoute(
        path: AppRoutes.signup,
        redirect: (context, state) => AppRoutes.login,
      ),
      GoRoute(
        path: AppRoutes.recover,
        builder: (context, state) => const RecoverRequestScreen(),
      ),
      GoRoute(
        path: AppRoutes.recoverConfirm,
        // The number travels in memory (`extra`), never on disk.
        redirect: (context, state) =>
            state.extra is String ? null : AppRoutes.recover,
        builder: (context, state) =>
            RecoverConfirmScreen(phone: state.extra! as String),
      ),
      StatefulShellRoute.indexedStack(
        builder: (context, state, navigationShell) =>
            AppShell(navigationShell: navigationShell),
        branches: [
          StatefulShellBranch(
            routes: [
              GoRoute(
                path: AppRoutes.events,
                builder: (context, state) => const EventsScreen(),
              ),
            ],
          ),
          StatefulShellBranch(
            routes: [
              GoRoute(
                path: AppRoutes.settlement,
                builder: (context, state) => const SettlementScreen(),
              ),
            ],
          ),
          StatefulShellBranch(
            routes: [
              GoRoute(
                path: AppRoutes.profile,
                builder: (context, state) => const ProfileScreen(),
                routes: [
                  fullScreen('edit', const ProfileEditScreen()),
                  fullScreen('security', const SecurityScreen()),
                  fullScreen('email', const EmailSetupScreen()),
                  fullScreen('sessions', const SessionsScreen()),
                  fullScreen('billing', const PurchaseScreen()),
                  fullScreen('delete', const DeleteAccountScreen()),
                ],
              ),
            ],
          ),
        ],
      ),
    ],
  );
  ref.onDispose(() {
    router.dispose();
    authChanged.dispose();
  });
  return router;
});
