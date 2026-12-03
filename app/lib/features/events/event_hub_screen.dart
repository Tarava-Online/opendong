import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../api/events_api.dart';
import '../../api/group_models.dart';
import '../../core/jalali_format.dart';
import '../../events/event_logic.dart';
import '../../events/event_providers.dart';
import '../../expenses/receipt_services.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../expenses/expense_format.dart';
import '../expenses/expenses_screen.dart';
import '../groups/group_widgets.dart';
import '../groups/person_sheets.dart' show showPersonSheet;
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import '../settlement/event_dong_section.dart';
import 'attendee_picker_screen.dart';
import 'event_form_screen.dart';
import 'event_format.dart';
import 'event_services.dart';
import 'event_widgets.dart';
import 'participant_sheets.dart';

/// One event: its facts, who comes, the guests and what may be done with it.
/// Kept in memory only.
class EventHubScreen extends ConsumerStatefulWidget {
  const EventHubScreen({required this.eventId, super.key});

  final String eventId;

  @override
  ConsumerState<EventHubScreen> createState() => _EventHubScreenState();
}

class _EventHubScreenState extends ConsumerState<EventHubScreen> {
  late final String _groupId;
  EventDetail? _event;
  List<Person> _people = const [];
  ApiException? _loadError;
  bool _busy = false;

  /// The event turned out to be gone and the screen is closing.
  bool _left = false;

  /// For the expenses entry; null until known or when it cannot be fetched.
  int? _expenseTotal;

  @override
  void initState() {
    super.initState();
    // The route is only open while there is a current group.
    _groupId = ref.read(currentGroupProvider)!.id;
    _load();
  }

  EventListController get _list => ref.read(eventListProvider.notifier);

  Future<void> _load() async {
    if (_left) return;
    final events = ref.read(eventsApiProvider);
    final groups = ref.read(groupsApiProvider);
    try {
      final event = await events.event(_groupId, widget.eventId);
      // Names of the organizer and of bearers who stay at home.
      final people = await groups.people(_groupId);
      if (!mounted) return;
      setState(() {
        _event = event;
        _people = people;
        _loadError = null;
      });
      await _loadExpenseTotal();
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound) return _close(e);
      setState(() => _loadError = e);
    }
  }

  /// A failure only leaves the total out: the list screen says what is wrong.
  Future<void> _loadExpenseTotal() async {
    if (!mounted) return;
    int? total;
    try {
      final list = await ref
          .read(expensesApiProvider)
          .expenses(_groupId, widget.eventId);
      total = list.total;
    } on ApiException {
      total = null;
    }
    if (mounted) setState(() => _expenseTotal = total);
  }

  /// Back to the list, saying why.
  Future<void> _close(ApiException e) async {
    if (_left) return;
    _left = true;
    final list = _list;
    showMessage(context, eventErrorText(AppLocalizations.of(context), e));
    _pop();
    await list.refresh();
  }

  void _pop() {
    if (context.canPop()) {
      context.pop();
    } else {
      context.go(AppRoutes.events);
    }
  }

  /// Shows the event as the server now has it, here and in the list.
  Future<void> _reload() async {
    if (!mounted) return;
    final list = _list;
    await _load();
    if (!_left) await list.refresh();
  }

  /// Runs a change, then reloads (also after a refusal: someone else may have
  /// changed the event).
  Future<void> _change(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
    } on ApiException catch (e) {
      if (mounted) {
        showMessage(context, eventErrorText(AppLocalizations.of(context), e));
      }
    }
    await _reload();
    if (mounted) setState(() => _busy = false);
  }

  Future<void> _onAction(EventAction action, EventDetail event) async {
    switch (action) {
      case EventAction.edit:
        await _push(EventFormScreen(event: event, groupId: _groupId));
      case EventAction.publish:
        await _confirmed(
          title: (l) => l.publishQuestion,
          body: (l) => l.publishNote,
          label: (l) => l.publishEvent,
          action: (api) => api.publish(_groupId, event.id),
        );
      case EventAction.cancel:
        await _confirmed(
          title: (l) => l.cancelEventQuestion,
          body: (l) => l.cancelEventNote,
          label: (l) => l.cancelEvent,
          action: (api) => api.cancel(_groupId, event.id),
        );
      case EventAction.finalize:
        await _confirmed(
          title: (l) => l.finalizeQuestion,
          body: (l) => l.finalizeNote,
          label: (l) => l.finalizeEvent,
          action: (api) => api.finalize(_groupId, event.id),
        );
      case EventAction.reopen:
        await _reopen(event);
      case EventAction.transfer:
        await _transfer(event);
      case EventAction.delete:
        await _delete(event);
    }
  }

  Future<void> _confirmed({
    required String Function(AppLocalizations) title,
    required String Function(AppLocalizations) body,
    required String Function(AppLocalizations) label,
    required Future<Object?> Function(EventsApi api) action,
  }) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(eventsApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: title(l10n),
      body: body(l10n),
      confirmLabel: label(l10n),
    );
    if (confirmed && mounted) await _change(() => action(api));
  }

  /// Returns a finalized event to scheduled; the ledger entries of its
  /// finalize are reversed by the server.
  Future<void> _reopen(EventDetail event) async {
    final l10n = AppLocalizations.of(context);
    final ledger = ref.read(ledgerApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.reopenQuestion,
      body: l10n.reopenNote,
      confirmLabel: l10n.reopenEvent,
    );
    if (!confirmed || !mounted) return;
    await _change(() async {
      final reopened = await ledger.reopenEvent(_groupId, event.id);
      refreshLedger(ref.invalidate);
      if (reopened == null && mounted) {
        // Saved, but the caller can no longer see the event.
        _left = true;
        showMessage(context, l10n.reopenHidden);
        _pop();
        await _list.refresh();
      }
    });
  }

  Future<void> _transfer(EventDetail event) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(eventsApiProvider);
    final candidates = organizerCandidates(event);
    final chosen = await showDialog<EventAttendee>(
      context: context,
      builder: (context) => SimpleDialog(
        title: Text(l10n.transferOrganizer),
        children: [
          if (candidates.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 24),
              child: Text(l10n.noTransferCandidate),
            ),
          for (final candidate in candidates)
            SimpleDialogOption(
              key: Key('organizer-${candidate.personId}'),
              onPressed: () => Navigator.of(context).pop(candidate),
              child: Text(candidate.displayName!),
            ),
        ],
      ),
    );
    if (chosen == null || !mounted) return;
    final confirmed = await confirmDialog(
      context,
      title: l10n.transferQuestion(chosen.displayName!),
      body: l10n.transferNote,
      confirmLabel: l10n.transferConfirm,
    );
    if (confirmed && mounted) {
      await _change(
        () => api.transferOrganizer(_groupId, event.id, chosen.personId),
      );
    }
  }

  Future<void> _delete(EventDetail event) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(eventsApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.deleteDraftQuestion,
      body: l10n.deleteDraftNote,
      confirmLabel: l10n.deleteDraft,
    );
    if (!confirmed || !mounted || _busy) return;
    setState(() => _busy = true);
    try {
      await api.deleteEvent(_groupId, event.id);
    } on ApiException catch (e) {
      if (mounted) {
        showMessage(context, eventErrorText(l10n, e));
        await _reload();
        if (mounted) setState(() => _busy = false);
      }
      return;
    }
    if (!mounted) return;
    _left = true;
    final list = _list;
    _pop();
    await list.refresh();
  }

  Future<void> _push(Widget screen) async {
    await Navigator.of(context, rootNavigator: true).push<Object?>(
      MaterialPageRoute(builder: (context) => screen),
    );
    await _reload();
  }

  Future<void> _sheet(Widget sheet) async {
    await showPersonSheet(context, sheet);
    await _reload();
  }

  Future<void> _editAttendees(EventDetail event) {
    final api = ref.read(eventsApiProvider);
    final current = {for (final a in event.attendees) a.personId: a};
    return _push(
      AttendeePickerScreen(
        groupId: _groupId,
        initial: current.keys.toSet(),
        // The set is replaced: overrides of those who stay are sent again.
        save: (ids, _) => api.replaceAttendees(_groupId, event.id, [
          for (final id in ids) current[id]?.toInput() ?? AttendeeInput(id),
        ]),
      ),
    );
  }

  Future<void> _removeGuest(EventDetail event, EventGuest guest) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(eventsApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.removeGuestQuestion(guest.displayName),
      confirmLabel: l10n.removeGuest,
    );
    if (confirmed && mounted) {
      await _change(() => api.deleteGuest(_groupId, event.id, guest.id));
    }
  }

  Future<void> _openMaps(Uri uri) async {
    final opened = await ref.read(openMapsProvider)(uri);
    if (!opened && mounted) {
      showMessage(context, AppLocalizations.of(context).openMapsFailed);
    }
  }

  /// A person's name from the attendees or the group.
  String _name(AppLocalizations l10n, EventDetail event, String personId) {
    final attendee = event.attendees
        .where((a) => a.personId == personId)
        .firstOrNull;
    if (attendee != null) return attendee.displayName ?? l10n.deletedMember;
    final person = _people.where((p) => p.id == personId).firstOrNull;
    return person == null ? l10n.unknownPerson : personName(l10n, person);
  }

  /// Protected like the expense screens: the expenses entry shows the event's
  /// total.
  @override
  Widget build(BuildContext context) => SecureScreen(child: _screen(context));

  Widget _screen(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final event = _event;
    final error = _loadError;
    // Publishing has its own button in the header card.
    final actions = [
      if (event != null)
        for (final action in eventActions(event.capabilities))
          if (action != EventAction.publish) action,
    ];
    return Scaffold(
      appBar: AppBar(
        title: Text(l10n.eventTitle),
        actions: [
          if (event != null && actions.isNotEmpty)
            PopupMenuButton<EventAction>(
              tooltip: l10n.eventMenu,
              icon: const Icon(AppIcons.more),
              enabled: !_busy,
              onSelected: (action) => _onAction(action, event),
              itemBuilder: (context) => [
                for (final action in actions)
                  PopupMenuItem(
                    value: action,
                    child: Text(switch (action) {
                      EventAction.edit => l10n.editEvent,
                      // Filtered out above.
                      EventAction.publish => l10n.publishEvent,
                      EventAction.cancel => l10n.cancelEvent,
                      EventAction.finalize => l10n.finalizeEvent,
                      EventAction.reopen => l10n.reopenEvent,
                      EventAction.transfer => l10n.transferOrganizer,
                      EventAction.delete => l10n.deleteDraft,
                    }),
                  ),
              ],
            ),
        ],
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: _load,
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.all(tokens.pageMargin),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (error != null) ...[
                  Text(
                    eventErrorText(l10n, error),
                    textAlign: TextAlign.center,
                    style: AppTypography.bodyMd.copyWith(color: scheme.error),
                  ),
                  TextButton(onPressed: _load, child: Text(l10n.retryButton)),
                ],
                if (event == null && error == null)
                  const Center(child: CircularProgressIndicator()),
                if (event != null) ...[
                  _header(context, event),
                  ..._attendees(context, event),
                  ..._guests(context, event),
                  SizedBox(height: tokens.spaceSection),
                  ..._dongSection(event),
                  Card(
                    margin: EdgeInsets.only(bottom: tokens.spaceSm),
                    clipBehavior: Clip.antiAlias,
                    child: ListTile(
                      key: const Key('expenses-tile'),
                      leading: const IconBadge(icon: AppIcons.expenses),
                      title: Text(l10n.expensesTile),
                      subtitle: switch (_expenseTotal) {
                        final total? => Text(
                          l10n.expensesTileTotal(moneyText(l10n, total)),
                        ),
                        null => null,
                      },
                      trailing: const Icon(AppIcons.chevron),
                      onTap: () => _push(
                        ExpensesScreen(
                          groupId: _groupId,
                          eventId: event.id,
                          eventName: event.name,
                        ),
                      ),
                    ),
                  ),
                  for (final (icon, label) in [
                    (AppIcons.chat, l10n.chatTile),
                    (AppIcons.gallery, l10n.galleryTile),
                  ])
                    Card(
                      margin: EdgeInsets.only(bottom: tokens.spaceSm),
                      clipBehavior: Clip.antiAlias,
                      child: ListTile(
                        enabled: false,
                        leading: IconBadge(icon: icon),
                        title: Text(label),
                        subtitle: Text(l10n.comingSoon),
                      ),
                    ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }

  List<Widget> _dongSection(EventDetail event) {
    // No group while signing out: nothing to show.
    final group = ref.watch(currentGroupProvider);
    if (group == null || !_showsDong(event)) return const [];
    return [
      EventDongSection(
        event: event,
        groupId: _groupId,
        myPersonId: group.myPersonId,
        people: _people,
      ),
    ];
  }

  /// Shares exist for a live event (as a preview) and for a finalized one.
  bool _showsDong(EventDetail event) =>
      event.attendees.isNotEmpty &&
      (event.status == EventStatus.scheduled ||
          event.status == EventStatus.finalized ||
          event.status == EventStatus.settled);

  Widget _header(BuildContext context, EventDetail event) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final location = event.locationLabel;
    final uri = mapsUri(
      label: location,
      point: MapPoint.of(event.latitude, event.longitude),
    );
    final time = event.startTime;
    return Card(
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(event.name, style: AppTypography.headlineMd),
                ),
                SizedBox(width: tokens.spaceSm),
                PhaseChip(phase: event.phase),
              ],
            ),
            SizedBox(height: tokens.spaceMd),
            IconLine(
              icon: AppIcons.calendar,
              text: formatEventDates(l10n, event.startDate, event.endDate),
            ),
            if (time != null)
              IconLine(
                icon: AppIcons.time,
                text: l10n.startsAt(localDigits(l10n, time)),
              ),
            IconLine(
              icon: AppIcons.profile,
              text: l10n.organizerIs(
                _name(l10n, event, event.organizerPersonId),
              ),
            ),
            if (uri != null)
              TextButton.icon(
                key: const Key('open-maps'),
                style: TextButton.styleFrom(
                  alignment: AlignmentDirectional.centerStart,
                  padding: EdgeInsets.zero,
                ),
                onPressed: () => _openMaps(uri),
                icon: const Icon(AppIcons.place),
                label: Text(location ?? l10n.openInMaps),
              ),
            if (event.status == EventStatus.draft) ...[
              SizedBox(height: tokens.spaceSm),
              Text(
                l10n.draftNote,
                style: AppTypography.bodySm.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
            ],
            if (eventActions(
              event.capabilities,
            ).contains(EventAction.publish)) ...[
              SizedBox(height: tokens.spaceMd),
              FilledButton(
                key: const Key('publish-event'),
                onPressed: _busy
                    ? null
                    : () => _onAction(EventAction.publish, event),
                child: Text(l10n.publishEvent),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _sectionTitle(BuildContext context, String title, Widget? action) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.only(
        top: tokens.spaceSection,
        bottom: tokens.spaceSm,
      ),
      child: Row(
        children: [
          Expanded(child: Text(title, style: AppTypography.titleMd)),
          ?action,
        ],
      ),
    );
  }

  List<Widget> _attendees(BuildContext context, EventDetail event) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final editable = canEditParticipants(event) && !_busy;
    final frozen = event.isFrozen || event.attendees.any((a) => a.frozen);
    return [
      _sectionTitle(
        context,
        '${l10n.attendeesSection} '
        '(${localDigits(l10n, '${event.attendees.length}')})',
        frozen
            ? Pill(label: l10n.frozenBadge)
            : canEditParticipants(event)
            ? TextButton.icon(
                onPressed: editable ? () => _editAttendees(event) : null,
                icon: const Icon(AppIcons.edit),
                label: Text(l10n.editAttendees),
              )
            : null,
      ),
      if (frozen)
        Padding(
          padding: EdgeInsets.only(bottom: tokens.spaceSm),
          child: Text(l10n.frozenNote, style: AppTypography.bodySm),
        ),
      if (event.attendees.isEmpty) Text(l10n.noAttendees),
      for (final household in groupAttendees(event.attendees))
        Card(
          key: Key('event-household-${household.bearerPersonId}'),
          margin: EdgeInsets.only(bottom: tokens.spaceMd),
          clipBehavior: Clip.antiAlias,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              ColoredBox(
                color: scheme.surfaceContainerLow,
                child: Padding(
                  padding: EdgeInsets.symmetric(
                    horizontal: tokens.spaceLg,
                    vertical: tokens.spaceSm,
                  ),
                  child: Text(
                    [
                      l10n.householdOf(
                        _name(l10n, event, household.bearerPersonId),
                      ),
                      if (!household.bearerAttends) l10n.bearerAbsent,
                    ].join(' • '),
                    style: AppTypography.labelLg,
                  ),
                ),
              ),
              for (final attendee in household.attendees)
                _attendeeRow(context, event, attendee, editable),
            ],
          ),
        ),
    ];
  }

  Widget _attendeeRow(
    BuildContext context,
    EventDetail event,
    EventAttendee attendee,
    bool editable,
  ) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final name = _name(l10n, event, attendee.personId);
    final bearer = _name(l10n, event, attendee.bearerPersonId);
    final overridden =
        attendee.weightOverridePermille != null ||
        attendee.bearerOverridePersonId != null;
    final weight = l10n.weightSummary(
      weightText(l10n, attendee.weightPermille),
    );
    final pays = attendee.bearerPersonId == attendee.personId
        ? l10n.selfPays
        : l10n.paidBy(bearer);
    return ListTile(
      key: Key('attendee-${attendee.personId}'),
      title: Text(name),
      subtitle: Wrap(
        spacing: tokens.spaceSm,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text('$weight • $pays', style: AppTypography.bodySm),
          if (overridden) Pill(label: l10n.overrideBadge),
          if (attendee.kind == PersonKind.dependent)
            Pill(label: l10n.dependentBadge),
        ],
      ),
      trailing: editable ? const Icon(AppIcons.edit) : null,
      onTap: editable
          ? () => _sheet(
              AttendeeSheet(
                groupId: _groupId,
                eventId: event.id,
                attendee: attendee,
                name: name,
                bearerName: bearer,
                people: _people,
              ),
            )
          : null,
    );
  }

  List<Widget> _guests(BuildContext context, EventDetail event) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final editable = canEditParticipants(event);
    Widget sheet(EventGuest? guest) => GuestSheet(
      groupId: _groupId,
      eventId: event.id,
      sponsors: eligibleSponsors(_people, event),
      guest: guest,
    );
    return [
      _sectionTitle(
        context,
        '${l10n.guestsSection} '
        '(${localDigits(l10n, '${event.guests.length}')})',
        editable
            ? TextButton.icon(
                onPressed: _busy ? null : () => _sheet(sheet(null)),
                icon: const Icon(AppIcons.personAdd),
                label: Text(l10n.addGuest),
              )
            : null,
      ),
      if (event.guests.isEmpty) Text(l10n.noGuests),
      for (final guest in event.guests)
        Card(
          margin: EdgeInsets.only(bottom: tokens.spaceSm),
          clipBehavior: Clip.antiAlias,
          child: ListTile(
            key: Key('guest-${guest.id}'),
            title: Text(guest.displayName),
            subtitle: Wrap(
              spacing: tokens.spaceSm,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  l10n.weightSummary(weightText(l10n, guest.weightPermille)),
                  style: AppTypography.bodySm,
                ),
                Pill(label: guestModeLabel(l10n, guest.mode)),
                if (guest.sponsorPersonId case final sponsor?)
                  Text(
                    l10n.paidBy(_name(l10n, event, sponsor)),
                    style: AppTypography.bodySm,
                  ),
              ],
            ),
            trailing: editable
                ? PopupMenuButton<bool>(
                    tooltip: l10n.guestMenu(guest.displayName),
                    icon: const Icon(AppIcons.more),
                    enabled: !_busy,
                    onSelected: (remove) => remove
                        ? _removeGuest(event, guest)
                        : _sheet(sheet(guest)),
                    itemBuilder: (context) => [
                      PopupMenuItem(value: false, child: Text(l10n.editPerson)),
                      PopupMenuItem(value: true, child: Text(l10n.removeGuest)),
                    ],
                  )
                : null,
          ),
        ),
    ];
  }
}
