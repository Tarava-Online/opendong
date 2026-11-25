import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../auth/auth_providers.dart';
import '../features/auth/email_setup_screen.dart';
import '../features/auth/login_screen.dart';
import '../features/auth/profile_gate_screen.dart';
import '../features/auth/recover_confirm_screen.dart';
import '../features/auth/recover_request_screen.dart';
import '../features/auth/signup_screen.dart';
import '../features/events/events_screen.dart';
import '../features/profile/delete_account_screen.dart';
import '../features/profile/profile_edit_screen.dart';
import '../features/profile/profile_screen.dart';
import '../features/profile/security_screen.dart';
import '../features/profile/sessions_screen.dart';
import '../features/settlement/settlement_screen.dart';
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
  static const splash = '/splash';
  static const login = '/login';
  static const signup = '/signup';
  static const recover = '/recover';
  static const recoverConfirm = '/recover/confirm';
  static const emailSetup = '/email-setup';
  static const profileGate = '/profile-loading';

  static const _signedOutRoutes = {login, signup, recover, recoverConfirm};

  /// Where an [AuthState] sends a request for [location]; null = stay.
  static String? redirectFor(AuthState auth, String location) {
    switch (auth.status) {
      case AuthStatus.unknown:
        return location == splash ? null : splash;
      case AuthStatus.signedOut:
        return _signedOutRoutes.contains(location) ? null : login;
      case AuthStatus.signedIn:
        // Without a profile the email requirement cannot be checked.
        if (auth.needsProfile) {
          return location == profileGate ? null : profileGate;
        }
        // A verified email is required before the shell (ADR-0003).
        if (auth.needsEmail) {
          return location == emailSetup ? null : emailSetup;
        }
        final isAuthRoute =
            _signedOutRoutes.contains(location) ||
            location == splash ||
            location == profileGate ||
            location == emailSetup;
        return isAuthRoute ? events : null;
    }
  }
}

final appRouterProvider = Provider<GoRouter>((ref) {
  final authChanged = ValueNotifier<int>(0);
  // Only what the redirect reads. Refreshing on every profile edit would race
  // with a screen closing itself and bring it back.
  ref.listen(
    authControllerProvider.select(
      (auth) => (auth.status, auth.needsProfile, auth.needsEmail),
    ),
    (_, _) => authChanged.value++,
  );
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
    ),
    routes: [
      GoRoute(
        path: AppRoutes.splash,
        builder: (context, state) =>
            const Scaffold(body: Center(child: CircularProgressIndicator())),
      ),
      GoRoute(
        path: AppRoutes.profileGate,
        builder: (context, state) => const ProfileGateScreen(),
      ),
      GoRoute(
        path: AppRoutes.login,
        builder: (context, state) => const LoginScreen(),
      ),
      GoRoute(
        path: AppRoutes.signup,
        builder: (context, state) => const SignupScreen(),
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
      GoRoute(
        path: AppRoutes.emailSetup,
        builder: (context, state) => const EmailSetupScreen(),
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
                  fullScreen('email', const EmailSetupScreen(changing: true)),
                  fullScreen('sessions', const SessionsScreen()),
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
