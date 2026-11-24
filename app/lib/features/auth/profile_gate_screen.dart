import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'auth_widgets.dart';

/// Holds a signed-in user whose profile is not loaded yet (offline start,
/// server error): until then the app cannot tell whether the email step is
/// done. Retries on request and when the app returns to the foreground.
class ProfileGateScreen extends ConsumerStatefulWidget {
  const ProfileGateScreen({super.key});

  @override
  ConsumerState<ProfileGateScreen> createState() => _ProfileGateScreenState();
}

class _ProfileGateScreenState extends ConsumerState<ProfileGateScreen> {
  late final AppLifecycleListener _lifecycle;

  AuthController get _auth => ref.read(authControllerProvider.notifier);

  @override
  void initState() {
    super.initState();
    _lifecycle = AppLifecycleListener(onResume: () => _auth.loadProfile());
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final failed = ref.watch(authControllerProvider).profileFailed;
    return AuthPage(
      children: [
        if (!failed) ...[
          const Center(child: CircularProgressIndicator()),
          SizedBox(height: tokens.spaceLg),
        ],
        Text(
          failed ? l10n.profileLoadFailed : l10n.profileLoading,
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceXl),
        if (failed) ...[
          FilledButton(
            onPressed: () => _auth.loadProfile(),
            child: Text(l10n.retryButton),
          ),
          SizedBox(height: tokens.spaceSm),
        ],
        TextButton(
          onPressed: () => _auth.logout(),
          child: Text(l10n.exitAccount),
        ),
      ],
    );
  }
}
