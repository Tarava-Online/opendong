import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/event_models.dart';
import '../../auth/auth_providers.dart';
import '../../events/event_logic.dart';
import '../../events/event_providers.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../../theme/brand_logo.dart';
import '../auth/auth_error_text.dart';
import '../groups/group_switcher.dart';
import 'event_format.dart';
import 'event_widgets.dart';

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

    final items = <Widget>[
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
      if (events != null && events.isEmpty && error == null)
        message(emptyListText(l10n, filter)),
      for (final event in events ?? const <EventSummary>[])
        _EventCard(event: event),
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

    return Column(
      children: [
        Padding(
          padding: EdgeInsets.symmetric(
            horizontal: tokens.pageMargin,
            vertical: tokens.spaceSm,
          ),
          child: SizedBox(
            width: double.infinity,
            child: SegmentedButton<EventFilter>(
              showSelectedIcon: false,
              // Four words side by side: little padding, and a label that is
              // still too wide (large text, narrow phone) shrinks whole.
              style: ButtonStyle(
                padding: WidgetStatePropertyAll(
                  EdgeInsets.symmetric(horizontal: tokens.spaceXs),
                ),
              ),
              segments: [
                for (final value in EventFilter.values)
                  ButtonSegment(
                    value: value,
                    label: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Text(filterLabel(l10n, value), maxLines: 1),
                    ),
                  ),
              ],
              selected: {filter},
              onSelectionChanged: (selection) => ref
                  .read(eventFilterProvider.notifier)
                  .select(selection.single),
            ),
          ),
        ),
        Expanded(
          child: RefreshIndicator(
            onRefresh: refresh,
            // Built lazily: the next page is asked for when its spinner at
            // the end comes into reach.
            child: ListView.builder(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: EdgeInsets.fromLTRB(
                tokens.pageMargin,
                tokens.spaceSm,
                tokens.pageMargin,
                _fabClearance,
              ),
              itemCount: items.length,
              itemBuilder: (context, index) => items[index],
            ),
          ),
        ),
      ],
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

class _EventCard extends StatelessWidget {
  const _EventCard({required this.event});

  final EventSummary event;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final location = event.locationLabel;
    return Card(
      key: Key('event-${event.id}'),
      margin: EdgeInsets.only(bottom: tokens.spaceMd),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => context.push(AppRoutes.event(event.id)),
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(event.name, style: AppTypography.titleMd),
                  ),
                  SizedBox(width: tokens.spaceSm),
                  PhaseChip(phase: event.phase),
                ],
              ),
              SizedBox(height: tokens.spaceSm),
              IconLine(
                icon: AppIcons.calendar,
                text: formatEventDates(l10n, event.startDate, event.endDate),
              ),
              if (location != null)
                IconLine(icon: AppIcons.place, text: location),
              SizedBox(height: tokens.spaceMd),
              const Divider(height: 1),
              SizedBox(height: tokens.spaceMd),
              Row(
                children: [
                  Expanded(
                    child: IconLine(
                      icon: AppIcons.group,
                      text: l10n.attendeeCount(event.attendeeCount),
                    ),
                  ),
                  Icon(
                    AppIcons.chevron,
                    size: 18,
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}
