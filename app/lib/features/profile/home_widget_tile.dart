import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../home_widget/home_widget_platform.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_typography.dart';
import '../events/event_widgets.dart';
import 'profile_widgets.dart';

/// Offers the quick expense widget for the home screen. Only shown where the
/// launcher can be asked to add it.
class HomeWidgetTile extends ConsumerWidget {
  const HomeWidgetTile({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    return ListTile(
      key: const Key('add-home-widget'),
      leading: const IconBadge(icon: AppIcons.smartphone),
      title: Text(l10n.homeWidgetAdd, style: AppTypography.bodyMd),
      subtitle: Text(l10n.homeWidgetHint, style: AppTypography.bodySm),
      trailing: const Icon(AppIcons.chevron),
      onTap: () async {
        final asked = await ref.read(homeWidgetPlatformProvider).pin();
        if (!asked && context.mounted) {
          showMessage(context, l10n.homeWidgetFailed);
        }
      },
    );
  }
}
