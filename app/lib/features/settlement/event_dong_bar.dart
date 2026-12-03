import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/event_models.dart';
import '../../api/group_models.dart';
import '../../api/ledger_models.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../expenses/expense_format.dart';
import '../profile/platform_services.dart';
import 'event_dong_section.dart';

/// What [personId] has to carry: the whole household's charge for who pays,
/// else the own share. Null for someone who takes no part.
int? myDongAmount(EventDong dong, String personId) {
  for (final bearer in dong.bearers) {
    if (bearer.personId == personId) return bearer.charged;
  }
  for (final row in dong.participants) {
    if (row.kind != DongParticipantKind.guest && row.id == personId) {
      return row.share;
    }
  }
  return null;
}

/// The fixed bar of an event: the caller's share, which opens the full table,
/// and the finalize button.
class EventDongBar extends ConsumerWidget {
  const EventDongBar({
    required this.event,
    required this.myPersonId,
    required this.showShare,
    required this.onDetails,
    required this.onFinalize,
    super.key,
  });

  final EventDetail event;
  final String myPersonId;

  /// Whether the event has shares to show.
  final bool showShare;
  final VoidCallback onDetails;

  /// Null when the caller may not finalize.
  final VoidCallback? onFinalize;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final dong = showShare ? ref.watch(eventDongProvider(event.id)) : null;
    final data = dong?.value;
    final amount = data == null ? null : myDongAmount(data, myPersonId);
    return Material(
      color: scheme.surfaceContainerLowest,
      shape: Border(top: BorderSide(color: scheme.outlineVariant)),
      child: SafeArea(
        top: false,
        child: Padding(
          padding: EdgeInsets.symmetric(
            horizontal: tokens.pageMargin,
            vertical: tokens.spaceMd,
          ),
          child: Row(
            children: [
              if (showShare)
                Expanded(
                  child: InkWell(
                    key: const Key('dong-bar'),
                    onTap: onDetails,
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Flexible(
                              child: Text(
                                amount == null
                                    ? l10n.dongDetails
                                    : data!.preview
                                    ? l10n.yourDongPreview
                                    : l10n.yourDong,
                                style: AppTypography.bodySm.copyWith(
                                  color: scheme.onSurfaceVariant,
                                ),
                              ),
                            ),
                            Icon(
                              AppIcons.chevron,
                              size: 16,
                              color: scheme.onSurfaceVariant,
                            ),
                          ],
                        ),
                        if (amount != null)
                          FittedBox(
                            fit: BoxFit.scaleDown,
                            child: Text(
                              moneyText(l10n, amount),
                              key: const Key('my-dong'),
                              style: AppTypography.headlineMd.copyWith(
                                color: scheme.primary,
                                fontFeatures: const [
                                  FontFeature.tabularFigures(),
                                ],
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                )
              else
                const Spacer(),
              if (onFinalize != null) ...[
                SizedBox(width: tokens.spaceMd),
                FilledButton(
                  key: const Key('finalize-event'),
                  onPressed: onFinalize,
                  child: Text(l10n.finishAndSplit),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// Everyone's share of an event on its own screen.
class EventDongScreen extends StatelessWidget {
  const EventDongScreen({
    required this.event,
    required this.groupId,
    required this.myPersonId,
    required this.people,
    super.key,
  });

  final EventDetail event;
  final String groupId;
  final String myPersonId;
  final List<Person> people;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return SecureScreen(
      child: Scaffold(
        appBar: AppBar(title: Text(event.name)),
        body: SafeArea(
          child: SingleChildScrollView(
            padding: EdgeInsets.all(tokens.pageMargin),
            child: EventDongSection(
              event: event,
              groupId: groupId,
              myPersonId: myPersonId,
              people: people,
            ),
          ),
        ),
      ),
    );
  }
}
