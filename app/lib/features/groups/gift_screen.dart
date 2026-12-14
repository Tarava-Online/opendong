import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/group_models.dart';
import '../../billing/gift_api.dart';
import '../../billing/gift_providers.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import 'group_widgets.dart';

/// On the group screen: the running gift, else the way to a gift code where
/// one can be used, else nothing.
class GroupGiftCard extends ConsumerWidget {
  const GroupGiftCard({required this.groupId, super.key});

  final String groupId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final gift = ref.watch(groupGiftProvider(groupId)).value?.running;
    if (gift == null && !ref.watch(giftEntryProvider(groupId))) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: EdgeInsets.only(bottom: tokens.spaceMd),
      child: Card(
        clipBehavior: Clip.antiAlias,
        child: gift == null
            ? ListTile(
                key: const Key('gift-entry'),
                leading: const Icon(AppIcons.gift),
                title: Text(l10n.giftEntryTitle),
                subtitle: Text(l10n.giftEntryBody),
                trailing: const Icon(AppIcons.chevron),
                onTap: () => context.push(AppRoutes.groupGift),
              )
            : ListTile(
                key: const Key('gift-running'),
                leading: const Icon(AppIcons.gift),
                title: Text(
                  l10n.giftRunning(formatDay(l10n, gift.validUntil)),
                ),
                subtitle: Text(
                  l10n.giftPhotosLeft(gift.photosLeft, gift.photosMax),
                ),
              ),
      ),
    );
  }
}

/// Use a gift code for the group that was current when the screen opened. It
/// names no number before the code is used: only the server knows them.
class GiftScreen extends ConsumerStatefulWidget {
  const GiftScreen({super.key});

  @override
  ConsumerState<GiftScreen> createState() => _GiftScreenState();
}

class _GiftScreenState extends ConsumerState<GiftScreen>
    with AuthFormState<GiftScreen> {
  final _code = TextEditingController();
  late final Group _group;

  /// The answer to the code.
  GroupGiftState? _answer;

  @override
  void initState() {
    super.initState();
    // The route is only open while there is a current group.
    _group = ref.read(currentGroupProvider)!;
  }

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  Future<void> _redeem() async {
    final api = ref.read(giftApiProvider);
    await submit(() async {
      final answer = await api.redeem(_group.id, _code.text.trim());
      if (!mounted) return;
      setState(() => _answer = answer);
      // The chat and the files underneath wait for this to open.
      ref.invalidate(groupGiftProvider(_group.id));
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final known = ref.watch(groupGiftProvider(_group.id)).value;
    final offered = ref.watch(giftCodesOfferedProvider);
    final gift = (_answer ?? known)?.running;
    return AuthPage(
      appBar: AppBar(title: Text(l10n.giftTitle)),
      children: [
        if (gift != null)
          AuthCard(
            key: const Key('gift-result'),
            children: [
              Text(
                l10n.giftRunning(formatDay(l10n, gift.validUntil)),
                style: AppTypography.titleMd,
              ),
              Text(
                l10n.giftPhotosLeft(gift.photosLeft, gift.photosMax),
                style: AppTypography.bodyMd,
              ),
              Text(l10n.giftAfterEnd, style: AppTypography.bodyMd),
            ],
          )
        else if (known == null)
          const Center(child: CircularProgressIndicator())
        // An error of the code just sent stays readable after the last place
        // is gone.
        else if (!offered || (!known.canRedeem && error == null))
          Text(
            l10n.giftNotOpen,
            key: const Key('gift-not-open'),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd,
          )
        else
          Form(
            key: formKey,
            child: AuthCard(
              children: [
                Text(
                  l10n.giftIntro(_group.name),
                  style: AppTypography.bodyMd,
                ),
                AuthTextField(
                  key: const Key('gift-code'),
                  label: l10n.giftCodeLabel,
                  controller: _code,
                  textInputAction: TextInputAction.done,
                  // The length the contract accepts.
                  inputFormatters: [LengthLimitingTextInputFormatter(64)],
                  onSubmitted: _redeem,
                  validator: (v) => requiredValidator(l10n, v),
                ),
                if (error != null) AuthErrorBanner(error: error!),
                AuthSubmitButton(
                  key: const Key('gift-submit'),
                  label: l10n.giftSubmit,
                  busy: busy,
                  onPressed: _redeem,
                ),
              ],
            ),
          ),
      ],
    );
  }
}
