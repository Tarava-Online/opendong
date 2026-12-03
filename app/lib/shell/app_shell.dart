import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';

import '../config/app_config.dart';
import '../l10n/gen/app_localizations.dart';
import '../router/app_router.dart';
import '../theme/app_icons.dart';

/// Bottom-navigation shell around the three top-level destinations.
class AppShell extends StatelessWidget {
  const AppShell({required this.navigationShell, super.key});

  final StatefulNavigationShell navigationShell;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final showBanner = kDebugMode && !AppConfig.isServerConfigured;
    return Scaffold(
      body: Column(
        children: [
          if (showBanner) const _ServerNotConfiguredBanner(),
          Expanded(child: navigationShell),
        ],
      ),
      floatingActionButtonLocation: FloatingActionButtonLocation.endFloat,
      floatingActionButton: navigationShell.currentIndex == 0
          ? FloatingActionButton.extended(
              onPressed: () => context.push(AppRoutes.eventNew),
              icon: const Icon(AppIcons.add),
              label: Text(l10n.newEvent),
            )
          : null,
      bottomNavigationBar: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Divider(height: 1),
          NavigationBar(
            selectedIndex: navigationShell.currentIndex,
            onDestinationSelected: (index) => navigationShell.goBranch(
              index,
              initialLocation: index == navigationShell.currentIndex,
            ),
            destinations: [
              NavigationDestination(
                icon: const Icon(AppIcons.events),
                label: l10n.navEvents,
              ),
              NavigationDestination(
                icon: const Icon(AppIcons.settlement),
                label: l10n.navSettlement,
              ),
              NavigationDestination(
                icon: const Icon(AppIcons.profile),
                label: l10n.navProfile,
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _ServerNotConfiguredBanner extends StatelessWidget {
  const _ServerNotConfiguredBanner();

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Material(
      color: scheme.errorContainer,
      child: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
          child: Row(
            children: [
              Icon(AppIcons.cloudOff, color: scheme.onErrorContainer),
              const SizedBox(width: 8),
              Text(
                AppLocalizations.of(context).serverNotConfigured,
                style: Theme.of(context).textTheme.labelLarge?.copyWith(
                  color: scheme.onErrorContainer,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
