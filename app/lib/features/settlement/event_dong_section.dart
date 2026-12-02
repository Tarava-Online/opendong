import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../api/group_models.dart';
import '../../api/ledger_models.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../expenses/expense_format.dart';
import '../groups/group_widgets.dart';
import '../profile/profile_widgets.dart';

/// Everyone's share of an event, from `eventDong`: weight, who pays, the share,
/// what each payer paid and is charged, and the guests' dues. Computed by the
/// server only; the caller's own row is highlighted. A scheduled event shows a
/// preview.
class EventDongSection extends ConsumerWidget {
  const EventDongSection({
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

  String _personName(AppLocalizations l10n, String? id) {
    for (final attendee in event.attendees) {
      if (attendee.personId == id) {
        return attendee.displayName ?? l10n.deletedMember;
      }
    }
    for (final person in people) {
      if (person.id == id) return personName(l10n, person);
    }
    return l10n.deletedMember;
  }

  String _guestName(AppLocalizations l10n, String id) {
    for (final guest in event.guests) {
      if (guest.id == id) return guest.displayName;
    }
    return l10n.deletedMember;
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final dong = ref.watch(eventDongProvider(event.id));
    return Card(
      margin: EdgeInsets.only(bottom: tokens.spaceSm),
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: dong.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => Row(
            children: [
              Expanded(
                child: Text(
                  authErrorText(
                    l10n,
                    error is ApiException
                        ? error
                        : const ApiException(ApiErrorCode.unknown),
                  ),
                  style: AppTypography.bodyMd.copyWith(color: scheme.error),
                ),
              ),
              TextButton(
                onPressed: () => ref.invalidate(eventDongProvider(event.id)),
                child: Text(l10n.retryButton),
              ),
            ],
          ),
          data: (data) {
            if (data == null) return const SizedBox.shrink();
            return _content(context, ref, data);
          },
        ),
      ),
    );
  }

  Widget _content(BuildContext context, WidgetRef ref, EventDong dong) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final api = ref.read(ledgerApiProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(l10n.dongTitle, style: AppTypography.headlineMd),
        SizedBox(height: tokens.spaceXs),
        if (dong.preview)
          Text(
            l10n.dongPreview,
            style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
          ),
        Text(
          l10n.dongTotal(moneyText(l10n, dong.total)),
          style: AppTypography.titleMd,
        ),
        SizedBox(height: tokens.spaceSm),
        for (final row in dong.participants) _participant(context, row),
        SizedBox(height: tokens.spaceMd),
        Text(l10n.dongBearersTitle, style: AppTypography.titleMd),
        for (final bearer in dong.bearers)
          ListTile(
            key: Key('dong-bearer-${bearer.personId}'),
            contentPadding: EdgeInsets.zero,
            dense: true,
            tileColor: bearer.personId == myPersonId
                ? scheme.surfaceContainerHigh
                : null,
            title: Text(_personName(l10n, bearer.personId)),
            subtitle: Text(
              l10n.dongBearerLine(
                moneyText(l10n, bearer.paid),
                moneyText(l10n, bearer.charged),
                moneyText(l10n, bearer.net),
              ),
            ),
          ),
        if (dong.guestDues.isNotEmpty) ...[
          SizedBox(height: tokens.spaceMd),
          Text(l10n.dongGuestDuesTitle, style: AppTypography.titleMd),
          for (final due in dong.guestDues)
            ListTile(
              key: Key('guest-due-${due.guestId}'),
              contentPadding: EdgeInsets.zero,
              dense: true,
              title: Text(
                l10n.dongGuestDueLine(
                  _guestName(l10n, due.guestId),
                  moneyText(l10n, due.amount),
                  _personName(l10n, due.creditorPersonId),
                ),
              ),
              subtitle: due.receivedAt == null
                  ? null
                  : Text(
                      l10n.dongReceived,
                      style: AppTypography.bodySm.copyWith(
                        color: scheme.secondary,
                      ),
                    ),
              trailing: due.canMark && due.id != null
                  ? TextButton(
                      onPressed: () async {
                        final dueId = due.id!;
                        try {
                          if (due.receivedAt == null) {
                            await api.markGuestDueReceived(
                              groupId,
                              event.id,
                              dueId,
                            );
                          } else {
                            await api.unmarkGuestDueReceived(
                              groupId,
                              event.id,
                              dueId,
                            );
                          }
                        } on ApiException catch (e) {
                          if (context.mounted) showApiError(context, e);
                        }
                        ref.invalidate(eventDongProvider(event.id));
                      },
                      child: Text(
                        due.receivedAt == null
                            ? l10n.dongMarkReceived
                            : l10n.dongUnmarkReceived,
                      ),
                    )
                  : null,
            ),
        ],
      ],
    );
  }

  Widget _participant(BuildContext context, DongParticipant row) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final isGuest = row.kind == DongParticipantKind.guest;
    final mine = !isGuest && row.id == myPersonId;
    final name = isGuest ? _guestName(l10n, row.id) : _personName(l10n, row.id);
    final detail = [
      l10n.dongWeight(weightText(l10n, row.weightPermille)),
      if (isGuest && row.guestMode == GuestMode.self) l10n.dongGuestSelf,
      if (isGuest && row.guestMode == GuestMode.shared) l10n.dongGuestShared,
      if (row.bearerPersonId != null && row.bearerPersonId != row.id)
        l10n.dongPaidBy(_personName(l10n, row.bearerPersonId)),
    ].join(' · ');
    return DecoratedBox(
      key: Key('dong-${row.id}'),
      decoration: BoxDecoration(
        color: mine ? scheme.surfaceContainerHigh : null,
        borderRadius: BorderRadius.circular(tokens.radiusMd),
      ),
      child: ListTile(
        dense: true,
        contentPadding: EdgeInsets.symmetric(horizontal: tokens.spaceSm),
        title: Text(
          name,
          style: mine ? AppTypography.labelLg : AppTypography.bodyMd,
        ),
        subtitle: Text(detail),
        trailing: Text(
          moneyText(l10n, row.share),
          style: AppTypography.labelLg,
        ),
      ),
    );
  }
}
