/// How events are written out. Dates are Jalali in both languages.
library;

import 'package:shamsi_date/shamsi_date.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../core/formatting.dart';
import '../../events/event_logic.dart';
import '../../l10n/gen/app_localizations.dart';
import '../auth/auth_error_text.dart';

/// Digits of the app's language.
String localDigits(AppLocalizations l10n, String text) =>
    l10n.localeName == 'fa' ? toPersianDigits(text) : text;

String jalaliMonthName(AppLocalizations l10n, int month) =>
    l10n.jalaliMonth('m$month');

/// «۴ آذر ۱۴۰۵» / "4 Azar 1405".
String formatJalaliDay(AppLocalizations l10n, DateTime day) {
  final j = Jalali.fromDateTime(day);
  return l10n.dayMonthYear(
    localDigits(l10n, '${j.day}'),
    jalaliMonthName(l10n, j.month),
    localDigits(l10n, '${j.year}'),
  );
}

/// One day, or a range that names the month and year only as often as needed.
String formatEventDates(AppLocalizations l10n, DateTime start, DateTime? end) {
  if (end == null || end == start) return formatJalaliDay(l10n, start);
  final from = Jalali.fromDateTime(start);
  final to = Jalali.fromDateTime(end);
  final String first;
  if (from.year != to.year) {
    first = formatJalaliDay(l10n, start);
  } else if (from.month != to.month) {
    first = l10n.dayMonth(
      localDigits(l10n, '${from.day}'),
      jalaliMonthName(l10n, from.month),
    );
  } else {
    first = localDigits(l10n, '${from.day}');
  }
  return l10n.dateRange(first, formatJalaliDay(l10n, end));
}

String phaseLabel(AppLocalizations l10n, EventPhase phase) => switch (phase) {
  EventPhase.draft => l10n.phaseDraft,
  EventPhase.upcoming => l10n.phaseUpcoming,
  EventPhase.active => l10n.phaseActive,
  EventPhase.past => l10n.phasePast,
  EventPhase.cancelled => l10n.phaseCancelled,
  EventPhase.finalized => l10n.phaseFinalized,
  EventPhase.settled => l10n.phaseSettled,
};

String filterLabel(AppLocalizations l10n, EventFilter filter) =>
    switch (filter) {
      EventFilter.current => l10n.filterCurrent,
      EventFilter.past => l10n.filterPast,
      EventFilter.drafts => l10n.filterDrafts,
      EventFilter.closed => l10n.filterClosed,
    };

String emptyListText(AppLocalizations l10n, EventFilter filter) =>
    switch (filter) {
      EventFilter.current => l10n.eventsEmptyCurrent,
      EventFilter.past => l10n.eventsEmptyPast,
      EventFilter.drafts => l10n.eventsEmptyDrafts,
      EventFilter.closed => l10n.eventsEmptyClosed,
    };

String guestModeLabel(AppLocalizations l10n, GuestMode mode) => switch (mode) {
  GuestMode.self => l10n.guestModeSelf,
  GuestMode.sponsor => l10n.guestModeSponsor,
  GuestMode.shared => l10n.guestModeShared,
};

/// On event screens `not_found` means the event itself: gone, or no longer
/// visible to this user (the server does not say which).
String eventErrorText(AppLocalizations l10n, ApiException e) =>
    e.code == ApiErrorCode.notFound
    ? l10n.errorEventNotFound
    : authErrorText(l10n, e);
