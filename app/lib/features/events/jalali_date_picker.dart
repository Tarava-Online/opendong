import 'package:flutter/material.dart';
import 'package:shamsi_date/shamsi_date.dart';

import '../../core/jalali_format.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';

/// A month of the Jalali calendar to pick one day from. [first], [last],
/// [initial] and the result are calendar days (midnight UTC).
Future<DateTime?> showJalaliDatePicker(
  BuildContext context, {
  required DateTime initial,
  required DateTime first,
  required DateTime last,
}) => showDialog<DateTime>(
  context: context,
  builder: (context) =>
      JalaliDatePickerDialog(initial: initial, first: first, last: last),
);

class JalaliDatePickerDialog extends StatefulWidget {
  const JalaliDatePickerDialog({
    required this.initial,
    required this.first,
    required this.last,
    super.key,
  });

  final DateTime initial;
  final DateTime first;
  final DateTime last;

  @override
  State<JalaliDatePickerDialog> createState() => _JalaliDatePickerDialogState();
}

class _JalaliDatePickerDialogState extends State<JalaliDatePickerDialog> {
  late DateTime _selected = _clamp(widget.initial);

  /// The first day of the month on screen.
  late Jalali _month = _monthOf(_selected);

  DateTime _clamp(DateTime day) {
    if (day.isBefore(widget.first)) return widget.first;
    return day.isAfter(widget.last) ? widget.last : day;
  }

  static Jalali _monthOf(DateTime day) {
    final j = Jalali.fromDateTime(day);
    return Jalali(j.year, j.month);
  }

  /// [months] away from the month on screen, kept inside the allowed range.
  Jalali _shifted(int months) {
    final index = _month.year * 12 + _month.month - 1 + months;
    final target = Jalali(index ~/ 12, index % 12 + 1);
    final low = _monthOf(widget.first);
    final high = _monthOf(widget.last);
    if (target.julianDayNumber < low.julianDayNumber) return low;
    return target.julianDayNumber > high.julianDayNumber ? high : target;
  }

  Widget _step(IconData icon, String tooltip, int months) {
    final target = _shifted(months);
    return IconButton(
      tooltip: tooltip,
      icon: Icon(icon),
      onPressed: target.julianDayNumber == _month.julianDayNumber
          ? null
          : () => setState(() => _month = target),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    // The week starts on Saturday (weekDay 1).
    final blanks = _month.weekDay - 1;
    final cells = <Widget>[
      for (var d = 1; d <= 7; d++)
        Center(
          child: Text(l10n.jalaliWeekday('d$d'), style: AppTypography.labelSm),
        ),
      for (var i = 0; i < blanks; i++) const SizedBox.shrink(),
      for (var d = 1; d <= _month.monthLength; d++) _day(l10n, scheme, d),
    ];
    return Dialog(
      insetPadding: EdgeInsets.all(tokens.pageMargin),
      child: SingleChildScrollView(
        padding: EdgeInsets.all(tokens.spaceMd),
        child: SizedBox(
          width: 320,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                formatJalaliDay(l10n, _selected),
                style: AppTypography.titleMd,
              ),
              Row(
                children: [
                  _step(AppIcons.previousYear, l10n.previousYear, -12),
                  _step(AppIcons.previous, l10n.previousMonth, -1),
                  Expanded(
                    child: Text(
                      l10n.monthYear(
                        jalaliMonthName(l10n, _month.month),
                        localDigits(l10n, '${_month.year}'),
                      ),
                      textAlign: TextAlign.center,
                      style: AppTypography.labelLg,
                    ),
                  ),
                  _step(AppIcons.next, l10n.nextMonth, 1),
                  _step(AppIcons.nextYear, l10n.nextYear, 12),
                ],
              ),
              for (var row = 0; row < cells.length; row += 7)
                Row(
                  children: [
                    for (var i = row; i < row + 7; i++)
                      Expanded(
                        child: SizedBox(
                          height: 40,
                          child: i < cells.length ? cells[i] : null,
                        ),
                      ),
                  ],
                ),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  TextButton(
                    onPressed: () => Navigator.of(context).pop(),
                    child: Text(l10n.cancelButton),
                  ),
                  SizedBox(width: tokens.spaceSm),
                  FilledButton(
                    onPressed: () => Navigator.of(context).pop(_selected),
                    child: Text(l10n.confirmButton),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _day(AppLocalizations l10n, ColorScheme scheme, int day) {
    final date = Jalali(_month.year, _month.month, day).toUtcDateTime();
    final enabled =
        !date.isBefore(widget.first) && !date.isAfter(widget.last);
    final selected = date == _selected;
    return Semantics(
      selected: selected,
      child: InkWell(
        key: Key('day-${_month.year}-${_month.month}-$day'),
        customBorder: const CircleBorder(),
        onTap: enabled ? () => setState(() => _selected = date) : null,
        child: DecoratedBox(
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: selected ? scheme.primary : null,
          ),
          child: Center(
            child: Text(
              localDigits(l10n, '$day'),
              style: AppTypography.bodyMd.copyWith(
                color: selected
                    ? scheme.onPrimary
                    : enabled
                    ? scheme.onSurface
                    : scheme.outline,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
