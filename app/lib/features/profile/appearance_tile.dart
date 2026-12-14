import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_skin.dart';
import '../../theme/app_typography.dart';
import '../../theme/skin_providers.dart';
import '../events/event_widgets.dart';

String skinChoiceLabel(AppLocalizations l10n, SkinChoice choice) =>
    switch (choice) {
      SkinChoice.auto => l10n.appearanceAuto,
      SkinChoice.classic => l10n.appearanceClassic,
      SkinChoice.yalda => l10n.appearanceYalda,
    };

/// The «ظاهر برنامه» row of the profile and its chooser.
class AppearanceTile extends ConsumerWidget {
  const AppearanceTile({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final choice = ref.watch(skinChoiceProvider);
    return ListTile(
      leading: const IconBadge(icon: AppIcons.appearance),
      title: Text(l10n.appearanceMenu, style: AppTypography.bodyMd),
      subtitle: Text(
        skinChoiceLabel(l10n, choice),
        style: AppTypography.bodySm,
      ),
      trailing: const Icon(AppIcons.chevron),
      onTap: () async {
        // Read here: the profile can be gone when the dialog closes.
        final controller = ref.read(skinChoiceProvider.notifier);
        final picked = await showDialog<SkinChoice>(
          context: context,
          builder: (context) => SimpleDialog(
            title: Text(l10n.appearanceMenu),
            children: [
              for (final value in SkinChoice.values)
                ListTile(
                  key: Key('skin-${value.name}'),
                  selected: value == choice,
                  title: Text(skinChoiceLabel(l10n, value)),
                  subtitle: value == SkinChoice.auto
                      ? Text(l10n.appearanceAutoHint)
                      : null,
                  trailing: value == choice ? const Icon(AppIcons.check) : null,
                  onTap: () => Navigator.of(context).pop(value),
                ),
            ],
          ),
        );
        if (picked != null) await controller.select(picked);
      },
    );
  }
}
