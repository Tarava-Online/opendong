import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/event_models.dart';
import '../../auth/auth_providers.dart';
import '../../chat/chat_providers.dart';
import '../../core/jalali_format.dart';
import '../../events/event_logic.dart';
import '../../events/event_providers.dart';
import '../../files/gallery_seen.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_skin.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../../theme/brand_logo.dart';
import '../../theme/skin_widgets.dart';
import '../auth/auth_error_text.dart';
import '../expenses/expense_format.dart';
import '../groups/group_switcher.dart';
import '../groups/group_widgets.dart';
import 'cover_widgets.dart';
import 'email_reminder_card.dart';
import 'event_format.dart';
import 'event_widgets.dart';
import 'home_summary.dart';

/// Room under the last card for the floating "new event" button.
const double _fabClearance = 88;

/// The events of the current group that the user may see.
class EventsScreen extends ConsumerWidget {
  const EventsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final state = ref.watch(groupsControllerProvider);
    final refresh = ref.read(groupsControllerProvider.notifier).refresh;
    final error = state.error;
    final hasGroup = state.current != null;
    final userName = ref.watch(authControllerProvider).user?.displayName;
    return Scaffold(
      appBar: AppBar(
        leading: Padding(
          padding: EdgeInsetsDirectional.only(start: tokens.pageMargin),
          child: const Center(child: BrandLogo(size: 36)),
        ),
        leadingWidth: 36 + tokens.pageMargin,
        title: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            hasGroup ? const GroupSwitcher() : Text(l10n.navEvents),
            if (userName != null)
              Text(
                l10n.homeGreeting(userName),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.bodySm.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
              ),
          ],
        ),
        actions: [
          if (hasGroup)
            IconButton(
              tooltip: l10n.openGroup,
              icon: const Icon(AppIcons.group),
              onPressed: () => context.push(AppRoutes.group),
            ),
        ],
      ),
      body: hasGroup
          ? const _EventList()
          : Center(
              child: error == null
                  ? const CircularProgressIndicator()
                  : Padding(
                      padding: EdgeInsets.all(tokens.pageMargin),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(
                            l10n.groupsLoadFailed,
                            textAlign: TextAlign.center,
                          ),
                          Text(
                            authErrorText(l10n, error),
                            textAlign: TextAlign.center,
                          ),
                          TextButton(
                            onPressed: refresh,
                            child: Text(l10n.retryButton),
                          ),
                        ],
                      ),
                    ),
            ),
    );
  }
}

class _EventList extends ConsumerWidget {
  const _EventList();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final filter = ref.watch(eventFilterProvider);
    final state = ref.watch(eventListProvider);
    final events = state.events;
    final error = state.error;
    final controller = ref.read(eventListProvider.notifier);

    Future<void> refresh() async {
      final groups = ref.read(groupsControllerProvider.notifier);
      ref.invalidate(myBalanceProvider);
      ref.invalidate(fundProvider);
      unawaited(ref.read(chatUnreadProvider.notifier).refresh());
      await Future.wait([groups.refresh(), controller.refresh()]);
    }

    Widget message(String text, {Color? color}) => Padding(
      padding: EdgeInsets.all(tokens.spaceMd),
      child: Text(
        text,
        textAlign: TextAlign.center,
        style: AppTypography.bodyMd.copyWith(
          color: color ?? scheme.onSurfaceVariant,
        ),
      ),
    );

    final decorated = AppSkinTheme.isDecorated(context);

    final items = <Widget>[
      if (decorated) ...[const SkinBanner(), SizedBox(height: tokens.spaceMd)],
      const EmailReminderCard(),
      const HomeSummary(),
      SizedBox(height: tokens.spaceLg),
      // Wrapped, not scrolled: large text moves a chip to the next line.
      Wrap(
        spacing: tokens.spaceXs,
        children: [
          for (final value in EventFilter.values)
            ChoiceChip(
              showCheckmark: false,
              // Four side by side on a narrow phone.
              labelPadding: EdgeInsets.symmetric(horizontal: tokens.spaceXs),
              padding: EdgeInsets.symmetric(horizontal: tokens.spaceXs),
              labelStyle: AppTypography.labelSm.copyWith(
                color: filter == value ? scheme.onPrimary : scheme.onSurface,
              ),
              label: Text(filterLabel(l10n, value)),
              selected: filter == value,
              onSelected: (_) =>
                  ref.read(eventFilterProvider.notifier).select(value),
            ),
        ],
      ),
      SizedBox(height: tokens.spaceMd),
      Text(l10n.yourEvents, style: AppTypography.headlineMd),
      SizedBox(height: tokens.spaceMd),
      if (error != null) ...[
        message(l10n.eventsLoadFailed, color: scheme.error),
        message(eventErrorText(l10n, error), color: scheme.error),
        TextButton(
          onPressed: controller.refresh,
          child: Text(l10n.retryButton),
        ),
      ],
      if (events == null && error == null)
        const Center(child: CircularProgressIndicator()),
      if (events != null && events.isEmpty && error == null) ...[
        if (decorated) const Center(child: SkinArt(height: 96)),
        message(emptyListText(l10n, filter)),
      ],
      for (final event in events ?? const <EventSummary>[])
        // Keyed: a card never shows another event's picture while loading.
        _EventCard(key: ValueKey(event.id), event: event),
      if (events != null && state.nextCursor != null)
        if (state.moreError case final more?) ...[
          message(eventErrorText(l10n, more), color: scheme.error),
          TextButton(
            onPressed: controller.loadMore,
            child: Text(l10n.retryButton),
          ),
        ] else
          _LoadMore(
            key: ValueKey(state.nextCursor),
            onVisible: controller.loadMore,
          ),
    ];

    return RefreshIndicator(
      onRefresh: refresh,
      // Built lazily: the next page is asked for when its spinner at the end
      // comes into reach.
      child: ListView.builder(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: EdgeInsets.fromLTRB(
          tokens.pageMargin,
          tokens.spaceLg,
          tokens.pageMargin,
          _fabClearance,
        ),
        itemCount: items.length,
        itemBuilder: (context, index) => items[index],
      ),
    );
  }
}

class _LoadMore extends StatefulWidget {
  const _LoadMore({required this.onVisible, super.key});

  final VoidCallback onVisible;

  @override
  State<_LoadMore> createState() => _LoadMoreState();
}

class _LoadMoreState extends State<_LoadMore> {
  @override
  void initState() {
    super.initState();
    // Not during a build: loading changes the list's state.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) widget.onVisible();
    });
  }

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.all(tokens.spaceLg),
      child: const Center(child: CircularProgressIndicator()),
    );
  }
}

class _EventCard extends ConsumerWidget {
  const _EventCard({required this.event, super.key});

  final EventSummary event;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final scheme = Theme.of(context).colorScheme;
    final location = event.locationLabel;
    final cover = event.coverUrl;
    final myPersonId = ref.watch(
      currentGroupProvider.select((g) => g?.myPersonId),
    );
    // The fund of the home summary: one request for all cards.
    final custodianId = ref.watch(
      homeSummaryProvider.select((s) => s.fund?.custodianPersonId),
    );
    final custodian = custodianId != null && custodianId == myPersonId;
    final people = localDigits(
      l10n,
      '${event.attendeeCount + event.guestCount}',
    );
    final weight = event.weightTotalPermille;
    final peopleText = weight > 0
        ? l10n.peopleCountWeight(people, weightText(l10n, weight))
        : l10n.peopleCount(people);
    final unread = ref.watch(
      chatUnreadProvider.select((unread) => unread[event.id] ?? 0),
    );
    final newFiles = ref.watch(
      gallerySeenProvider.select(
        (seen) => seen?.countNew(event.id, event.recentFileTimes) ?? 0,
      ),
    );
    final total = event.expenseTotal;
    // From the stored finalize result: once settled it would still read as
    // money owed.
    final net = event.phase == EventPhase.finalized ? event.myNet : null;
    return Card(
      key: Key('event-${event.id}'),
      margin: EdgeInsets.only(bottom: tokens.spaceMd),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => context.push(AppRoutes.event(event.id)),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (cover != null)
              Stack(
                children: [
                  CoverImage(url: cover),
                  if (custodian)
                    PositionedDirectional(
                      top: tokens.spaceMd,
                      start: tokens.spaceMd,
                      child: Pill(label: l10n.custodianYouBadge),
                    ),
                ],
              ),
            Padding(
              padding: EdgeInsets.all(tokens.spaceLg),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(
                        child: Text(event.name, style: AppTypography.titleMd),
                      ),
                      SizedBox(width: tokens.spaceSm),
                      PhaseChip(phase: event.phase),
                    ],
                  ),
                  // Without a cover the badge has no picture to sit on.
                  if (custodian && cover == null) ...[
                    SizedBox(height: tokens.spaceXs),
                    Align(
                      alignment: AlignmentDirectional.centerStart,
                      child: Pill(label: l10n.custodianYouBadge),
                    ),
                  ],
                  SizedBox(height: tokens.spaceXs),
                  IconLine(
                    icon: location == null
                        ? AppIcons.calendar
                        : AppIcons.place,
                    text: [
                      ?location,
                      formatEventDates(l10n, event.startDate, event.endDate),
                    ].join(' • '),
                  ),
                  SizedBox(height: tokens.spaceMd),
                  const Divider(height: 1),
                  SizedBox(height: tokens.spaceMd),
                  Row(
                    children: [
                      if (event.attendeePreview.isEmpty)
                        Icon(
                          AppIcons.group,
                          size: 18,
                          color: scheme.onSurfaceVariant,
                        )
                      else
                        AvatarStack(people: event.attendeePreview),
                      SizedBox(width: tokens.spaceSm),
                      Expanded(
                        child: Text(peopleText, style: AppTypography.bodyMd),
                      ),
                      if (unread > 0) ...[
                        NewsBadge.messages(unread, icon: AppIcons.chat),
                        SizedBox(width: tokens.spaceXs),
                      ],
                      if (newFiles > 0) ...[
                        NewsBadge.files(newFiles, icon: AppIcons.gallery),
                        SizedBox(width: tokens.spaceXs),
                      ],
                      Icon(
                        AppIcons.chevron,
                        size: 18,
                        color: scheme.onSurfaceVariant,
                      ),
                    ],
                  ),
                  if (total > 0 || net != null) ...[
                    SizedBox(height: tokens.spaceSm),
                    Wrap(
                      alignment: WrapAlignment.spaceBetween,
                      spacing: tokens.spaceMd,
                      runSpacing: tokens.spaceXs,
                      children: [
                        if (total > 0)
                          Text(
                            l10n.eventExpenseTotal(moneyText(l10n, total)),
                            style: AppTypography.bodySm.copyWith(
                              color: scheme.onSurfaceVariant,
                            ),
                          ),
                        if (net != null)
                          Text(
                            net > 0
                                ? l10n.eventNetCredit(moneyText(l10n, net))
                                : net < 0
                                ? l10n.eventNetDue(moneyText(l10n, -net))
                                : l10n.eventNetEven,
                            style: AppTypography.labelLg.copyWith(
                              color: net < 0 ? scheme.error : scheme.secondary,
                            ),
                          ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
