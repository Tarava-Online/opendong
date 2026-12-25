import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth/auth_providers.dart';
import 'billing/purchase_controller.dart';
import 'expenses/receipt_services.dart';
import 'files/downloads.dart';
import 'files/upload_queue.dart';
import 'home_widget/home_widget_opener.dart';
import 'l10n/gen/app_localizations.dart';
import 'push/push_controller.dart';
import 'push/push_opener.dart';
import 'router/app_router.dart';
import 'theme/app_theme.dart';
import 'theme/remote_skin_providers.dart';
import 'theme/skin_providers.dart';

/// The messenger of the whole app, so that a note shown for one account can be
/// taken down when the session ends.
final rootMessengerKeyProvider = Provider<GlobalKey<ScaffoldMessengerState>>(
  (ref) => GlobalKey<ScaffoldMessengerState>(),
);

class DonginoApp extends ConsumerWidget {
  const DonginoApp({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Logout, an expired session or a deleted account: no decoded image (a
    // receipt, a photo) stays in memory for the next user.
    ref.listen(authControllerProvider.select((auth) => auth.status), (_, next) {
      if (next != AuthStatus.signedOut) return;
      clearImageMemory();
      // A note meant for the account that has gone (the groups it joined) must
      // not be read by the next person on this phone.
      ref.read(rootMessengerKeyProvider).currentState?.clearSnackBars();
      // Again after the frame that tears the screens down: a rebuild on the
      // way out must not leave an image behind.
      WidgetsBinding.instance
        ..addPostFrameCallback((_) => clearImageMemory())
        ..ensureVisualUpdate();
    });
    // Alive from the start: a new push endpoint and a tapped notification are
    // handled whichever screen is open.
    ref.listen(pushControllerProvider, (_, _) {});
    ref.listen(pushOpenerProvider, (_, _) {});
    ref.listen(homeWidgetOpenerProvider, (_, _) {});
    // Bazaar build only: restores a purchase the server does not know yet.
    ref.listen(billingStartupProvider, (_, _) {});
    // Uploads and downloads go on after their screen is closed, and stop when
    // the account changes: both need a listener at all times.
    ref.listen(uploadQueueProvider, (_, _) {});
    ref.listen(downloadsProvider, (_, _) {});
    final skin = ref.watch(appSkinProvider);
    final remote = ref.watch(remoteSkinProvider);
    return MaterialApp.router(
      scaffoldMessengerKey: ref.watch(rootMessengerKeyProvider),
      onGenerateTitle: (context) => AppLocalizations.of(context).appName,
      theme: AppTheme.lightFor(skin, remote),
      darkTheme: AppTheme.darkFor(skin, remote),
      themeMode: ThemeMode.system,
      locale: const Locale('fa'),
      supportedLocales: AppLocalizations.supportedLocales,
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      routerConfig: ref.watch(appRouterProvider),
    );
  }
}
