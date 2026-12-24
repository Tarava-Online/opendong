import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../auth/auth_providers.dart';
import '../../billing/billing_providers.dart';
import '../../games/games_providers.dart';
import '../../home_widget/home_widget_platform.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../push/push_controller.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../events/event_widgets.dart';
import '../games/adult_confirm_sheet.dart';
import 'appearance_tile.dart';
import 'avatar_section.dart';
import 'home_widget_tile.dart';
import 'notification_section.dart';
import 'platform_services.dart';
import 'privacy_link.dart';
import 'profile_widgets.dart';

/// Suggested name of the export file, e.g. `dongino-export-2026-11-25.json`.
String exportFileName(DateTime now) {
  String two(int v) => v.toString().padLeft(2, '0');
  return 'dongino-export-${now.year}-${two(now.month)}-${two(now.day)}.json';
}

/// The profile tab: photo, name and the way into every account screen.
class ProfileScreen extends ConsumerStatefulWidget {
  const ProfileScreen({super.key});

  @override
  ConsumerState<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends ConsumerState<ProfileScreen> {
  bool _exporting = false;
  bool _withdrawing = false;

  AuthController get _auth => ref.read(authControllerProvider.notifier);

  /// Downloads the user's data and hands it to the "save as" screen. The bytes
  /// stay in memory: nothing is written anywhere the user did not choose.
  Future<void> _export() async {
    if (_exporting) return;
    final api = ref.read(authApiProvider);
    final save = ref.read(saveFileProvider);
    setState(() => _exporting = true);
    try {
      final bytes = await api.export();
      // Left the account meanwhile: the data is dropped.
      if (!mounted) return;
      final saved = await save(exportFileName(DateTime.now()), bytes);
      if (saved && mounted) {
        showMessage(context, AppLocalizations.of(context).exportSaved);
      }
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    } on Exception {
      // The save screen or the chosen storage failed.
      if (mounted) {
        showMessage(context, AppLocalizations.of(context).exportSaveFailed);
      }
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  /// Takes the age confirmation back after the question.
  Future<void> _withdrawAdult() async {
    if (_withdrawing) return;
    final l10n = AppLocalizations.of(context);
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        key: const Key('adult-withdraw-dialog'),
        title: Text(l10n.profileAdultWithdrawTitle),
        content: Text(l10n.profileAdultWithdrawBody),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: Text(l10n.cancelButton),
          ),
          FilledButton(
            key: const Key('adult-withdraw-yes'),
            onPressed: () => Navigator.of(context).pop(true),
            child: Text(l10n.profileAdultWithdraw),
          ),
        ],
      ),
    );
    if (yes != true || !mounted) return;
    setState(() => _withdrawing = true);
    try {
      await _auth.withdrawAdult();
      // The catalogs answer differently now.
      ref.invalidate(gamesHomeProvider);
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    } finally {
      if (mounted) setState(() => _withdrawing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final user = ref.watch(authControllerProvider).user;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.navProfile)),
      body: user == null
          ? const SizedBox.expand()
          : RefreshIndicator(
              onRefresh: () => Future.wait([
                _auth.refreshProfile(),
                ref.read(pushControllerProvider.notifier).refresh(),
              ]),
              child: ListView(
                padding: EdgeInsets.all(tokens.pageMargin),
                children: [
                  Card(
                    child: Padding(
                      padding: EdgeInsets.all(tokens.spaceLg),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          AvatarSection(user: user),
                          SizedBox(height: tokens.spaceSm),
                          Text(
                            user.displayName,
                            textAlign: TextAlign.center,
                            style: AppTypography.headlineMd.copyWith(
                              color: scheme.onSurface,
                            ),
                          ),
                          Text(
                            user.phone,
                            textAlign: TextAlign.center,
                            textDirection: TextDirection.ltr,
                            style: AppTypography.bodyMd.copyWith(
                              color: scheme.onSurfaceVariant,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                  Padding(
                    padding: EdgeInsets.only(
                      top: tokens.spaceSection,
                      bottom: tokens.spaceSm,
                    ),
                    child: Text(
                      l10n.profileAccountSection,
                      style: AppTypography.titleMd,
                    ),
                  ),
                  Card(
                    clipBehavior: Clip.antiAlias,
                    child: Column(
                      children: [
                        _MenuTile(
                          icon: AppIcons.edit,
                          label: l10n.editProfile,
                          onTap: () => context.push(AppRoutes.profileEdit),
                        ),
                        const Divider(height: 1),
                        _MenuTile(
                          icon: AppIcons.lock,
                          label: l10n.securityTitle,
                          onTap: () => context.push(AppRoutes.profileSecurity),
                        ),
                        const Divider(height: 1),
                        _MenuTile(
                          icon: AppIcons.devices,
                          label: l10n.sessionsTitle,
                          onTap: () => context.push(AppRoutes.profileSessions),
                        ),
                        if (ref.watch(billingClientProvider).supported) ...[
                          const Divider(height: 1),
                          _MenuTile(
                            icon: AppIcons.chat,
                            label: l10n.billingMenu,
                            onTap: () =>
                                context.push(AppRoutes.profileBilling),
                          ),
                        ],
                        const Divider(height: 1),
                        const AppearanceTile(),
                        if (ref.watch(canPinHomeWidgetProvider).value ??
                            false) ...[
                          const Divider(height: 1),
                          const HomeWidgetTile(),
                        ],
                        const Divider(height: 1),
                        const PrivacyLinkTile(),
                        const Divider(height: 1),
                        _MenuTile(
                          icon: AppIcons.download,
                          label: l10n.exportData,
                          busy: _exporting,
                          onTap: _export,
                        ),
                      ],
                    ),
                  ),
                  SizedBox(height: tokens.spaceSm),
                  Card(
                    clipBehavior: Clip.antiAlias,
                    child: _AdultTile(
                      confirmed: user.adultConfirmed,
                      busy: _withdrawing,
                      onConfirm: () => confirmAdultAge(context),
                      onWithdraw: _withdrawAdult,
                    ),
                  ),
                  const NotificationSection(),
                  SizedBox(height: tokens.spaceLg),
                  OutlinedButton.icon(
                    onPressed: _auth.logout,
                    icon: const Icon(AppIcons.logout),
                    label: Text(l10n.logout),
                  ),
                  SizedBox(height: tokens.spaceSm),
                  TextButton.icon(
                    style: TextButton.styleFrom(foregroundColor: scheme.error),
                    onPressed: () => context.push(AppRoutes.profileDelete),
                    icon: const Icon(AppIcons.delete),
                    label: Text(l10n.deleteAccount),
                  ),
                ],
              ),
            ),
    );
  }
}

/// «محتوای رک»: whether the account confirmed its age, with the one action
/// that changes it.
class _AdultTile extends StatelessWidget {
  const _AdultTile({
    required this.confirmed,
    required this.busy,
    required this.onConfirm,
    required this.onWithdraw,
  });

  final bool confirmed;
  final bool busy;
  final VoidCallback onConfirm;
  final VoidCallback onWithdraw;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return ListTile(
      key: const Key('profile-adult'),
      leading: const IconBadge(icon: Icons.verified_user_outlined),
      title: Text(l10n.profileAdultRow, style: AppTypography.bodyMd),
      subtitle: Text(
        confirmed ? l10n.profileAdultConfirmed : l10n.profileAdultNotConfirmed,
        key: const Key('profile-adult-state'),
      ),
      trailing: TextButton(
        key: const Key('profile-adult-action'),
        onPressed: busy ? null : (confirmed ? onWithdraw : onConfirm),
        child: Text(
          confirmed ? l10n.profileAdultWithdraw : l10n.profileAdultConfirmAction,
        ),
      ),
    );
  }
}

class _MenuTile extends StatelessWidget {
  const _MenuTile({
    required this.icon,
    required this.label,
    required this.onTap,
    this.busy = false,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    return ListTile(
      leading: IconBadge(icon: icon),
      title: Text(label, style: AppTypography.bodyMd),
      trailing: busy
          ? const SizedBox.square(
              dimension: 20,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          : const Icon(AppIcons.chevron),
      onTap: busy ? null : onTap,
    );
  }
}
