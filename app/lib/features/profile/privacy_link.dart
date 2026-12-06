/// The link to the public privacy policy: one place that opens it, shared by
/// the profile menu and the purchase screen.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../config/app_config.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_typography.dart';
import '../events/event_widgets.dart';

/// Opens [uri] in the external browser; false when nothing took it. There is
/// no canLaunchUrl probe on purpose (it would need an Android `<queries>`
/// entry).
typedef OpenExternalUrl = Future<bool> Function(Uri uri);

final openPrivacyPageProvider = Provider<OpenExternalUrl>((ref) {
  return (uri) async {
    try {
      return await launchUrl(uri, mode: LaunchMode.externalApplication);
    } on PlatformException {
      return false;
    }
  };
});

Future<void> _open(BuildContext context, WidgetRef ref) async {
  final messenger = ScaffoldMessenger.of(context);
  final failed = AppLocalizations.of(context).privacyPolicyOpenFailed;
  final opened = await ref.read(openPrivacyPageProvider)(
    Uri.parse(AppConfig.privacyPolicyUrl),
  );
  if (!opened) messenger.showSnackBar(SnackBar(content: Text(failed)));
}

/// A row of the profile menu.
class PrivacyLinkTile extends ConsumerWidget {
  const PrivacyLinkTile({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return ListTile(
      key: const Key('privacy-link'),
      leading: const IconBadge(icon: AppIcons.lock),
      title: Text(
        AppLocalizations.of(context).privacyPolicy,
        style: AppTypography.bodyMd,
      ),
      trailing: const Icon(AppIcons.chevron),
      onTap: () => _open(context, ref),
    );
  }
}

/// A quiet text button for the foot of a screen.
class PrivacyLinkButton extends ConsumerWidget {
  const PrivacyLinkButton({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Center(
      child: TextButton(
        key: const Key('privacy-link'),
        onPressed: () => _open(context, ref),
        child: Text(AppLocalizations.of(context).privacyPolicy),
      ),
    );
  }
}
