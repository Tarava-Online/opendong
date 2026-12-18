import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../config/app_config.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../push/push_controller.dart';
import '../../push/push_platform.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';

/// Whether this build may tell the user to install another app. The Bazaar
/// build may not: there the setting is hidden when nothing on the phone can
/// deliver.
final mayAskForDistributorProvider = Provider<bool>(
  (ref) => !AppConfig.useBazaarBilling,
);

/// Addresses keep their left-to-right order inside the Persian text.
String _serverList(List<String> servers) =>
    [for (final server in servers) '\u2066$server\u2069'].join('\n');

/// Notifications on or off for this device (ADR-0008).
class NotificationSection extends ConsumerWidget {
  const NotificationSection({super.key});

  Future<String?> _pick(BuildContext context, List<String> distributors) async {
    if (!context.mounted) return null;
    return showDialog<String>(
      context: context,
      builder: (context) => SimpleDialog(
        title: Text(AppLocalizations.of(context).pushPickDistributor),
        children: [
          for (final name in distributors)
            SimpleDialogOption(
              onPressed: () => Navigator.of(context).pop(name),
              child: name == builtInDistributorName
                  ? Text(AppLocalizations.of(context).pushPickBuiltIn)
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(name, textDirection: TextDirection.ltr),
                        // Said only where there is a delayed choice too.
                        if (distributors.contains(builtInDistributorName))
                          Text(
                            AppLocalizations.of(context).pushPickInstant,
                            style: AppTypography.bodySm,
                          ),
                      ],
                    ),
            ),
        ],
      ),
    );
  }

  String _description(AppLocalizations l10n, PushState push) {
    if (push.availability == PushAvailability.unavailable) {
      return l10n.pushUnavailable;
    }
    final error = push.error;
    if (error != null) return authErrorText(l10n, error);
    return switch (push.problem) {
      PushProblem.permissionDenied => l10n.pushPermissionDenied,
      PushProblem.noDistributor => l10n.pushNoDistributor(
        _serverList(push.servers),
      ),
      PushProblem.invalidEndpoint => l10n.pushWrongServer(
        _serverList(push.servers),
      ),
      PushProblem.registrationFailed => l10n.pushRegistrationFailed,
      null => _delayed(push) ? l10n.pushBuiltInHint : l10n.pushSettingHint,
    };
  }

  /// The app delivers by itself and late, or would do so without asking.
  bool _delayed(PushState push) => push.on
      ? push.builtIn && !push.instant
      : push.receivers.length == 1 &&
            push.receivers.single == builtInDistributorName;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final mayAsk = ref.watch(mayAskForDistributorProvider);
    final push = ref.watch(pushControllerProvider);
    if (push.availability == PushAvailability.unsupported ||
        push.availability == PushAvailability.loading) {
      return const SizedBox.shrink();
    }
    final nothingDelivers =
        !push.on &&
        (push.receivers.isEmpty || push.problem == PushProblem.noDistributor);
    if (!mayAsk &&
        push.availability != PushAvailability.failed &&
        nothingDelivers) {
      return const SizedBox.shrink();
    }
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final controller = ref.read(pushControllerProvider.notifier);
    final title = Text(l10n.pushSettingTitle, style: AppTypography.bodyMd);
    const icon = Icon(AppIcons.notifications);
    final enabled = push.availability == PushAvailability.ready && !push.busy;
    return Padding(
      padding: EdgeInsets.only(top: tokens.spaceLg),
      child: Card(
        clipBehavior: Clip.antiAlias,
        child: push.availability == PushAvailability.failed
            ? ListTile(
                leading: icon,
                title: title,
                subtitle: Text(l10n.pushStatusFailed),
                onTap: controller.refresh,
              )
            : Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SwitchListTile(
                    secondary: icon,
                    title: title,
                    subtitle: Text(_description(l10n, push)),
                    value: push.on,
                    onChanged: enabled
                        ? (value) {
                            if (value) {
                              controller.turnOn((list) => _pick(context, list));
                            } else {
                              controller.turnOff();
                            }
                          }
                        : null,
                  ),
                  if (push.availability == PushAvailability.ready &&
                      push.on &&
                      push.builtIn)
                    SwitchListTile(
                      key: const Key('push-instant'),
                      // In line with the text of the switch above.
                      secondary: const SizedBox.square(dimension: 24),
                      title: Text(
                        l10n.pushInstantTitle,
                        style: AppTypography.bodyMd,
                      ),
                      subtitle: Text(l10n.pushInstantHint),
                      value: push.instant,
                      onChanged: enabled ? controller.setInstant : null,
                    ),
                ],
              ),
      ),
    );
  }
}
