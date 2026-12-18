import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../games/game_models.dart';
import '../../games/games_providers.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../games/adult_confirm_sheet.dart';
import '../profile/profile_widgets.dart';
import 'fal_frame.dart';

enum FalAuthor { hafez, iraj }

/// The state of the adult fal in the games catalog of the current group.
/// Unknown (loading, failed, an old server): unavailable.
final irajStateProvider = Provider.autoDispose<FalIrajState>((ref) {
  final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
  if (groupId == null) return FalIrajState.unavailable;
  return ref.watch(gamesHomeProvider(groupId)).value?.falIraj ??
      FalIrajState.unavailable;
});

/// What a tap on the adult fal does for each state of the catalog: it opens
/// the screen, or tells why it cannot. [replace] swaps the screen below
/// instead of stacking one. `confirm` asks for the age first and opens the
/// screen only once it is confirmed; a cancelled sheet does nothing.
Future<void> openIrajFal(
  BuildContext context,
  FalIrajState state, {
  bool replace = false,
}) async {
  final l10n = AppLocalizations.of(context);
  switch (state) {
    case FalIrajState.confirm:
      if (!await confirmAdultAge(context) || !context.mounted) return;
      _pushIraj(context, replace: replace);
    case FalIrajState.open:
      _pushIraj(context, replace: replace);
    case FalIrajState.locked:
      showMessage(context, l10n.falIrajAdultsOnly);
    case FalIrajState.unavailable:
      showMessage(context, l10n.falIrajSoon);
  }
}

void _pushIraj(BuildContext context, {required bool replace}) {
  if (replace) {
    context.pushReplacement(AppRoutes.groupFalIraj);
  } else {
    context.push(AppRoutes.groupFalIraj);
  }
}

/// «حافظ» | «ایرج میرزا»: the second one is the adult fal; it follows the
/// catalog's `fal_iraj` and carries the «+۱۸» pill.
class FalAuthorSelector extends ConsumerWidget {
  const FalAuthorSelector({required this.current, super.key});

  final FalAuthor current;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final state = ref.watch(irajStateProvider);
    final hafez = current == FalAuthor.hafez;
    return Wrap(
      alignment: WrapAlignment.center,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: tokens.spaceSm,
      runSpacing: tokens.spaceSm,
      children: [
        _chip(
          key: const Key('fal-author-hafez'),
          label: l10n.falAuthorHafez,
          selected: hafez,
          onTap: hafez ? null : () => context.pushReplacement(AppRoutes.groupFal),
        ),
        _chip(
          key: const Key('fal-author-iraj'),
          label: l10n.falAuthorIraj,
          semantics: l10n.falIrajTileLabel,
          selected: !hafez,
          dim: !hafez ? false : state != FalIrajState.open,
          onTap: hafez
              ? () => openIrajFal(context, state, replace: true)
              : null,
          badge: Container(
            key: const Key('fal-iraj-badge'),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
            decoration: BoxDecoration(
              color: const Color(0xCC1E1410),
              borderRadius: BorderRadius.circular(12),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  l10n.gamesAdultBadge,
                  style: AppTypography.labelLg.copyWith(
                    color: Colors.white,
                    fontSize: 12,
                  ),
                ),
                if (state != FalIrajState.open) ...[
                  const SizedBox(width: 3),
                  const Icon(Icons.lock_outline, size: 13, color: Colors.white),
                ],
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _chip({
    required Key key,
    required String label,
    required bool selected,
    required VoidCallback? onTap,
    String? semantics,
    bool dim = false,
    Widget? badge,
  }) {
    return Semantics(
      label: semantics ?? label,
      button: true,
      selected: selected,
      excludeSemantics: true,
      onTap: onTap,
      child: GestureDetector(
        key: key,
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: Container(
          padding: EdgeInsets.symmetric(
            horizontal: badge == null ? 20 : 14,
            vertical: 8,
          ),
          decoration: BoxDecoration(
            color: selected ? falGold : null,
            border: selected
                ? null
                : Border.all(color: falGold.withValues(alpha: 0.5)),
            borderRadius: BorderRadius.circular(20),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                label,
                style: AppTypography.labelLg.copyWith(
                  color: selected
                      ? falLapis
                      : falIvory.withValues(alpha: dim ? 0.6 : 1),
                ),
              ),
              if (badge != null) ...[const SizedBox(width: 8), badge],
            ],
          ),
        ),
      ),
    );
  }
}
