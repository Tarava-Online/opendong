import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../api/expense_models.dart';
import '../../api/events_api.dart';
import '../../api/group_models.dart';
import '../../chat/chat_providers.dart';
import '../../config/app_config.dart';
import '../../events/event_logic.dart';
import '../../events/event_providers.dart';
import '../../expenses/expense_changes.dart';
import '../../expenses/receipt_services.dart';
import '../../files/gallery_seen.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../expenses/event_expenses_section.dart';
import '../expenses/expense_detail_screen.dart';
import '../expenses/expense_form_screen.dart';
import '../groups/group_widgets.dart';
import '../groups/person_sheets.dart' show showPersonSheet;
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import '../settlement/event_dong_bar.dart';
import 'attendee_picker_screen.dart';
import 'cover_widgets.dart';
import 'event_files_screen.dart';
import 'event_form_screen.dart';
import 'event_format.dart';
import 'event_services.dart';
import 'hub_widgets.dart';
import 'participant_sheets.dart';

/// One event: its facts, who comes, what was bought and the caller's share.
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

  /// Null until fetched, and after a failure.
  ExpenseList? _expenses;
  ApiException? _expensesError;
  int _expenseEpoch = 0;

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
      await _loadExpenses();
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound) return _close(e);
      setState(() => _loadError = e);
    }
  }

  /// A failure stays in the expense section; a gone event is noticed by
  /// [_load].
  Future<void> _loadExpenses() async {
    if (!mounted) return;
    final epoch = ++_expenseEpoch;
    ExpenseList? list;
    ApiException? error;
    try {
      list = await ref
          .read(expensesApiProvider)
          .expenses(_groupId, widget.eventId);
    } on ApiException catch (e) {
      error = e;
    }
    if (!mounted || epoch != _expenseEpoch) return;
    setState(() {
      _expenses = list;
      _expensesError = error;
    });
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
    ref.invalidate(eventDongProvider(widget.eventId));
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
      case EventAction.cover:
        await _cover(event);
      case EventAction.removeCover:
        await _removeCover(event);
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

  /// Changes or removes the cover of an event whose edit form is closed.
  Future<void> _cover(EventDetail event) async {
    if (_busy) return;
    final api = ref.read(eventsApiProvider);
    final change = await chooseCoverChange(
      context,
      canRemove: event.coverUrl != null,
    );
    if (change == null || !mounted || _busy) return;
    if (change == CoverChange.remove) return _removeCover(event);
    // Busy while picking too: no second picker, no other change.
    setState(() => _busy = true);
    final bytes = await pickCoverBytes(
      context,
      ref,
      change == CoverChange.camera ? PhotoSource.camera : PhotoSource.gallery,
    );
    if (!mounted) return;
    setState(() => _busy = false);
    if (bytes != null) {
      await _change(() => api.setCover(_groupId, event.id, bytes));
    }
  }

  Future<void> _removeCover(EventDetail event) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(eventsApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.removeCoverQuestion,
      confirmLabel: l10n.removeCover,
    );
    if (confirmed && mounted) {
      await _change(() => api.deleteCover(_groupId, event.id));
    }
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

  /// The map tab of an event without a place: who may edit the event puts the
  /// pin, the others read why there is no map.
  Future<void> _setPlace(EventDetail event) async {
    if (_busy) return;
    if (!event.capabilities.canEdit) {
      showMessage(context, AppLocalizations.of(context).eventHasNoPlace);
      return;
    }
    if (!AppConfig.isMapConfigured) {
      // Without a map the place is a text in the form.
      return _onAction(EventAction.edit, event);
    }
    final api = ref.read(eventsApiProvider);
    final point = await ref.read(pickMapPointProvider)(context, null);
    if (point == null || !mounted) return;
    await _change(
      () => api.updateEvent(_groupId, event.id, {
        'latitude': point.latitude,
        'longitude': point.longitude,
      }),
    );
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

  Future<void> _household(
    EventDetail event,
    AttendeeHousehold household,
  ) async {
    final l10n = AppLocalizations.of(context);
    String nameOf(String id) => _name(l10n, event, id);
    final attendee = await showModalBottomSheet<EventAttendee>(
      context: context,
      useRootNavigator: true,
      isScrollControlled: true,
      builder: (context) => HouseholdSheet(
        household: household,
        nameOf: nameOf,
        editable: canEditParticipants(event) && !_busy,
      ),
    );
    if (attendee == null || !mounted) return;
    await _sheet(
      AttendeeSheet(
        groupId: _groupId,
        eventId: event.id,
        attendee: attendee,
        name: nameOf(attendee.personId),
        bearerName: nameOf(attendee.bearerPersonId),
        people: _people,
        myPersonId: ref.read(currentGroupProvider)?.myPersonId,
      ),
    );
  }

  Future<void> _guestSheet(EventDetail event, EventGuest? guest) => _sheet(
    GuestSheet(
      groupId: _groupId,
      eventId: event.id,
      sponsors: eligibleSponsors(_people, event),
      guest: guest,
    ),
  );

  Future<void> _addExpense(EventDetail event) => _push(
    ExpenseFormScreen(
      groupId: _groupId,
      eventId: event.id,
      eventName: event.name,
    ),
  );

  Future<void> _openExpense(EventDetail event, ExpenseSummary expense) => _push(
    ExpenseDetailScreen(
      groupId: _groupId,
      eventId: event.id,
      eventName: event.name,
      expenseId: expense.id,
    ),
  );

  Future<void> _openDong(EventDetail event, String myPersonId) => _push(
    EventDongScreen(
      event: event,
      groupId: _groupId,
      myPersonId: myPersonId,
      people: _people,
    ),
  );

  /// Shares exist for a live event (as a preview) and for a finalized one.
  bool _showsDong(EventDetail event) =>
      event.attendees.isNotEmpty &&
      (event.status == EventStatus.scheduled ||
          event.status == EventStatus.finalized ||
          event.status == EventStatus.settled);

  /// Name of the event over its dates and place.
  Widget _title(AppLocalizations l10n, EventDetail? event) {
    if (event == null) return Text(l10n.eventTitle);
    final subtitle = [
      formatEventDates(l10n, event.startDate, event.endDate),
      ?event.locationLabel,
    ].join(' • ');
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(event.name, maxLines: 1, overflow: TextOverflow.ellipsis),
        Text(
          subtitle,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.bodySm.copyWith(
            color: Theme.of(context).colorScheme.onSurfaceVariant,
          ),
        ),
      ],
    );
  }

  /// Protected like the expense screens: it shows amounts.
  @override
  Widget build(BuildContext context) => SecureScreen(child: _screen(context));

  Widget _screen(BuildContext context) {
    // An expense from the home screen widget, saved on top of this screen.
    ref.listen(expenseChangesProvider, (_, _) => _reload());
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final event = _event;
    final error = _loadError;
    // No group while signing out.
    final myPersonId = ref.watch(currentGroupProvider)?.myPersonId;
    final canFinalize =
        event != null &&
        eventActions(event.capabilities).contains(EventAction.finalize);
    // Publishing has its own button in the body, finalizing in the bar.
    final actions = [
      if (event != null)
        for (final action in eventActions(
          event.capabilities,
          hasCover: event.coverUrl != null,
        ))
          if (action != EventAction.publish &&
              action != EventAction.finalize &&
              (action != EventAction.cover ||
                  event.status != EventStatus.cancelled))
            action,
    ];
    final showShare = event != null && _showsDong(event);
    return Scaffold(
      appBar: AppBar(
        title: _title(l10n, event),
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
                      EventAction.finalize => l10n.finalizeEvent,
                      EventAction.cancel => l10n.cancelEvent,
                      EventAction.reopen => l10n.reopenEvent,
                      EventAction.cover => l10n.coverAction,
                      EventAction.removeCover => l10n.removeCover,
                      EventAction.transfer => l10n.transferOrganizer,
                      EventAction.delete => l10n.deleteDraft,
                    }),
                  ),
              ],
            ),
        ],
      ),
      bottomNavigationBar:
          event != null && myPersonId != null && (showShare || canFinalize)
          ? EventDongBar(
              event: event,
              myPersonId: myPersonId,
              showShare: showShare,
              onDetails: () => _openDong(event, myPersonId),
              onFinalize: canFinalize
                  ? () {
                      if (!_busy) _onAction(EventAction.finalize, event);
                    }
                  : null,
            )
          : null,
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: _reload,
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
                if (event != null) ..._content(context, event),
              ],
            ),
          ),
        ),
      ),
    );
  }

  List<Widget> _content(BuildContext context, EventDetail event) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final uri = mapsUri(
      label: event.locationLabel,
      point: MapPoint.of(event.latitude, event.longitude),
    );
    final editable = canEditParticipants(event);
    final frozen = event.isFrozen || event.attendees.any((a) => a.frozen);
    final weight =
        event.attendees.fold<int>(0, (sum, a) => sum + a.weightPermille) +
        event.guests.fold<int>(0, (sum, g) => sum + g.weightPermille);
    final note = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    return [
      if (event.coverUrl case final cover?) ...[
        ClipRRect(
          borderRadius: BorderRadius.circular(tokens.radiusXl),
          child: CoverImage(url: cover),
        ),
        SizedBox(height: tokens.spaceMd),
      ],
      PrivacyStrip(attendeeCount: event.attendees.length),
      SizedBox(height: tokens.spaceMd),
      HubTabs(
        unreadMessages: ref.watch(
          chatUnreadProvider.select((unread) => unread[event.id] ?? 0),
        ),
        newFiles: ref.watch(
          gallerySeenProvider.select(
            (seen) => seen?.countNew(event.id, event.recentFileTimes) ?? 0,
          ),
        ),
        onMap: () => uri == null ? _setPlace(event) : _openMaps(uri),
        // Who may read is the server's decision; the screen shows nothing
        // for a 404.
        onChat: () => context.push(
          AppRoutes.eventChat(event.id),
          extra: event.name,
        ),
        onGallery: () => _push(
          EventFilesScreen(groupId: _groupId, eventId: event.id),
        ),
      ),
      SizedBox(height: tokens.spaceSm),
      OutlinedButton.icon(
        key: const Key('hub-games'),
        onPressed: () => context.push(AppRoutes.groupGames),
        icon: const Icon(AppIcons.entertainment),
        label: Text(l10n.gamesTitle),
      ),
      SizedBox(height: tokens.spaceMd),
      EventFacts(
        event: event,
        organizerName: _name(l10n, event, event.organizerPersonId),
      ),
      if (event.status == EventStatus.draft) ...[
        SizedBox(height: tokens.spaceSm),
        Text(l10n.draftNote, style: note),
      ],
      if (eventActions(event.capabilities).contains(EventAction.publish)) ...[
        SizedBox(height: tokens.spaceMd),
        FilledButton(
          key: const Key('publish-event'),
          onPressed: _busy
              ? null
              : () => _onAction(EventAction.publish, event),
          child: Text(l10n.publishEvent),
        ),
      ],
      HubSectionTitle(
        title: Text(
          l10n.attendeesWeights(weightText(l10n, weight)),
          style: AppTypography.titleMd,
        ),
        action: frozen
            ? Pill(label: l10n.frozenBadge)
            : editable
            ? TextButton.icon(
                onPressed: _busy ? null : () => _editAttendees(event),
                icon: const Icon(AppIcons.edit),
                label: Text(l10n.editAttendees),
              )
            : null,
      ),
      if (frozen)
        Padding(
          padding: EdgeInsets.only(bottom: tokens.spaceSm),
          child: Text(l10n.frozenNote, style: note),
        ),
      if (event.attendees.isEmpty) Text(l10n.noAttendees),
      AttendeeStrip(
        event: event,
        people: _people,
        nameOf: (id) => _name(l10n, event, id),
        onHousehold: (household) => _household(event, household),
        onAddGuest: editable ? () => _guestSheet(event, null) : null,
        onEditGuest: editable ? (guest) => _guestSheet(event, guest) : null,
        onRemoveGuest: editable
            ? (guest) => _removeGuest(event, guest)
            : null,
        busy: _busy,
      ),
      EventExpensesSection(
        list: _expenses,
        error: _expensesError,
        onRetry: _loadExpenses,
        onAdd: () => _addExpense(event),
        onOpen: (expense) => _openExpense(event, expense),
      ),
    ];
  }
}
