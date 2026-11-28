/// Jalali dates and localized digits, shared by every screen that shows a day.
library;

import 'package:shamsi_date/shamsi_date.dart';

import '../l10n/gen/app_localizations.dart';
import 'formatting.dart';

/// Digits of the app's language.
String localDigits(AppLocalizations l10n, String text) =>
    l10n.localeName == 'fa' ? toPersianDigits(text) : text;

String jalaliMonthName(AppLocalizations l10n, int month) =>
    l10n.jalaliMonth('m$month');

/// «۴ آذر ۱۴۰۵» / "4 Azar 1405". Uses the calendar day [day] carries: pass
/// `toLocal()` for an instant.
String formatJalaliDay(AppLocalizations l10n, DateTime day) {
  final j = Jalali.fromDateTime(day);
  return l10n.dayMonthYear(
    localDigits(l10n, '${j.day}'),
    jalaliMonthName(l10n, j.month),
    localDigits(l10n, '${j.year}'),
  );
}
