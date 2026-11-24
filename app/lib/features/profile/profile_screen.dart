import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';

/// Placeholder until the profile epic lands; only the logout action is real.
class ProfileScreen extends ConsumerWidget {
  const ProfileScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final user = ref.watch(authControllerProvider).user;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.navProfile)),
      body: Padding(
        padding: EdgeInsets.all(tokens.pageMargin),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (user != null) ...[
              Text(
                user.displayName,
                style: Theme.of(context).textTheme.headlineMedium,
              ),
              SizedBox(height: tokens.spaceXl),
            ],
            OutlinedButton(
              onPressed: () =>
                  ref.read(authControllerProvider.notifier).logout(),
              child: Text(l10n.logout),
            ),
          ],
        ),
      ),
    );
  }
}
