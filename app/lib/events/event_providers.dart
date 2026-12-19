import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../api/event_models.dart';
import '../api/events_api.dart';
import '../auth/auth_providers.dart';
import '../core/foreground_tick.dart';
import '../groups/group_providers.dart';
import 'event_logic.dart';

final eventsApiProvider = Provider<EventsApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return EventsApi(ref.watch(dioProvider));
});

final eventFilterProvider = NotifierProvider<EventFilterController, EventFilter>(
  EventFilterController.new,
);

class EventFilterController extends Notifier<EventFilter> {
  @override
  EventFilter build() => EventFilter.current;

  void select(EventFilter filter) => state = filter;
}

/// The pages of the current group's events fetched so far. Held in memory only.
class EventListState {
  const EventListState({
    this.events,
    this.nextCursor,
    this.error,
    this.loadingMore = false,
    this.moreError,
  });

  /// Null until the first page has arrived.
  final List<EventSummary>? events;
  final String? nextCursor;

  /// Why the last fetch of the first page failed.
  final ApiException? error;
  final bool loadingMore;

  /// Why the next page could not be fetched.
  final ApiException? moreError;
}

final eventListProvider = NotifierProvider<EventListController, EventListState>(
  EventListController.new,
);

class EventListController extends Notifier<EventListState> {
  static const int pageSize = 20;

  /// Changes with account, group, filter and refresh: older answers are
  /// dropped.
  int _epoch = 0;
  String? _groupId;
  EventFilter _filter = EventFilter.current;

  @override
  EventListState build() {
    // Another account never sees what this one fetched.
    ref.watch(authControllerProvider.select((auth) => auth.user?.id));
    _groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
    _filter = ref.watch(eventFilterProvider);
    _epoch++;
    ref.listen(foregroundTickProvider, (_, _) => unawaited(_look()));
    if (_groupId != null) Future.microtask(refresh);
    return const EventListState();
  }

  bool _isCurrent(int epoch) => ref.mounted && epoch == _epoch;

  /// Fetches the first page again; what is shown stays until it arrives.
  Future<void> refresh() async {
    if (!ref.mounted) return;
    final groupId = _groupId;
    if (groupId == null) return;
    final epoch = ++_epoch;
    state = EventListState(events: state.events, nextCursor: state.nextCursor);
    try {
      final page = await ref
          .read(eventsApiProvider)
          .events(groupId, phases: _filter.phases, limit: pageSize);
      if (!_isCurrent(epoch)) return;
      state = EventListState(events: page.events, nextCursor: page.nextCursor);
    } on ApiException catch (e) {
      if (!_isCurrent(epoch)) return;
      // Removed from the group: its events are not shown any longer.
      final gone = e.code == ApiErrorCode.notFound;
      state = EventListState(
        events: gone ? null : state.events,
        nextCursor: gone ? null : state.nextCursor,
        error: e,
      );
      if (gone) await ref.read(groupsControllerProvider.notifier).refresh();
    }
  }

  /// Looks for news without a word: a failure changes nothing. Not while more
  /// than the first page is shown, which would take the rest away.
  Future<void> _look() async {
    final groupId = _groupId;
    final before = state;
    final shown = before.events;
    if (groupId == null || shown == null || shown.length > pageSize) return;
    if (before.loadingMore) return;
    final epoch = _epoch;
    try {
      final page = await ref
          .read(eventsApiProvider)
          .events(groupId, phases: _filter.phases, limit: pageSize);
      if (!_isCurrent(epoch) || !identical(state, before)) return;
      state = EventListState(events: page.events, nextCursor: page.nextCursor);
    } on ApiException {
      // The next look tries again; pulling down shows the error.
    }
  }

  Future<void> loadMore() async {
    if (!ref.mounted) return;
    final groupId = _groupId;
    final cursor = state.nextCursor;
    final shown = state.events;
    if (groupId == null || cursor == null || shown == null) return;
    if (state.loadingMore) return;
    final epoch = _epoch;
    state = EventListState(
      events: shown,
      nextCursor: cursor,
      loadingMore: true,
    );
    try {
      final page = await ref
          .read(eventsApiProvider)
          .events(
            groupId,
            phases: _filter.phases,
            limit: pageSize,
            cursor: cursor,
          );
      if (!_isCurrent(epoch)) return;
      final known = {for (final e in shown) e.id};
      final added = [
        for (final e in page.events)
          if (!known.contains(e.id)) e,
      ];
      // A page that adds nothing, or hands back the same cursor, ends the
      // list: otherwise the always-visible "load more" row would ask forever.
      final next = added.isEmpty || page.nextCursor == cursor
          ? null
          : page.nextCursor;
      state = EventListState(events: [...shown, ...added], nextCursor: next);
    } on ApiException catch (e) {
      if (!_isCurrent(epoch)) return;
      // An unusable cursor: start over.
      if (e.code == ApiErrorCode.invalidCursor) return refresh();
      state = EventListState(events: shown, nextCursor: cursor, moreError: e);
    }
  }
}
