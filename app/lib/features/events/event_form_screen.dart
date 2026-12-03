import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../config/app_config.dart';
import '../../core/jalali_format.dart';
import '../../events/event_logic.dart';
import '../../events/event_providers.dart';
import '../../expenses/receipt_services.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../auth/auth_widgets.dart';
import '../expenses/receipt_widgets.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'attendee_picker_screen.dart';
import 'cover_widgets.dart';
import 'event_services.dart';
import 'jalali_date_picker.dart';

/// Creates an event in the current group, or changes the fields of [event].
class EventFormScreen extends ConsumerStatefulWidget {
  const EventFormScreen({this.event, this.groupId, super.key});

  /// Null to create one.
  final EventDetail? event;

  /// The group of [event]; the current one when creating.
  final String? groupId;

  @override
  ConsumerState<EventFormScreen> createState() => _EventFormScreenState();
}

class _EventFormScreenState extends ConsumerState<EventFormScreen>
    with AuthFormState<EventFormScreen> {
  /// Fixed when the screen opens, even if the current group changes.
  late final String _groupId;
  late final _name = TextEditingController(text: widget.event?.name);
  late final _location = TextEditingController(
    text: widget.event?.locationLabel,
  );
  late DateTime? _start = widget.event?.startDate;
  late DateTime? _end = widget.event?.endDate;
  late String? _time = widget.event?.startTime;
  late MapPoint? _point = MapPoint.of(
    widget.event?.latitude,
    widget.event?.longitude,
  );

  /// Null: everyone, which the server selects itself.
  Set<String>? _attendees;
  String? _dateError;

  /// A picked cover, in memory until the event is saved.
  Uint8List? _newCover;

  /// The stored cover is to be removed on save.
  bool _removeCover = false;
  bool _picking = false;

  /// Whoever creates an event organizes it.
  bool get _canEditCover => widget.event?.capabilities.canEditCover ?? true;

  @override
  void initState() {
    super.initState();
    // The route is only open while there is a current group.
    _groupId = widget.groupId ?? ref.read(currentGroupProvider)!.id;
  }

  @override
  void dispose() {
    _name.dispose();
    _location.dispose();
    super.dispose();
  }

  Future<void> _pickDate({required bool end}) async {
    final today = ref.read(todayProvider)();
    final start = _start;
    var first = kFirstEventDay;
    var last = kLastEventDay;
    if (end && start != null) {
      first = start;
      final limit = start.add(const Duration(days: kEventMaxSpanDays));
      if (limit.isBefore(last)) last = limit;
    }
    final picked = await showJalaliDatePicker(
      context,
      initial: (end ? _end ?? start : start) ?? today,
      first: first,
      last: last,
    );
    if (picked == null || !mounted) return;
    setState(() {
      if (end) {
        _end = picked;
      } else {
        _start = picked;
      }
      _dateError = null;
    });
  }

  Future<void> _pickTime() async {
    final current = parseTime(_time);
    final picked = await showTimePicker(
      context: context,
      initialTime: TimeOfDay(
        hour: current?.$1 ?? 18,
        minute: current?.$2 ?? 0,
      ),
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(alwaysUse24HourFormat: true),
        child: child!,
      ),
    );
    if (picked != null && mounted) {
      setState(() => _time = wireTime(picked.hour, picked.minute));
    }
  }

  Future<void> _pickPoint() async {
    final picked = await ref.read(pickMapPointProvider)(context, _point);
    if (picked != null && mounted) setState(() => _point = picked);
  }

  Future<void> _pickAttendees() async {
    final picked = await Navigator.of(context).push<Set<String>>(
      MaterialPageRoute(
        builder: (context) =>
            AttendeePickerScreen(groupId: _groupId, initial: _attendees),
      ),
    );
    if (picked != null && mounted) setState(() => _attendees = picked);
  }

  Future<void> _pickCover() async {
    final l10n = AppLocalizations.of(context);
    final source = await choosePhotoSource(context);
    if (source == null || !mounted || _picking || busy) return;
    final pick = ref.read(pickPhotoProvider);
    final prepare = ref.read(prepareReceiptProvider);
    final discard = ref.read(discardReceiptFilesProvider);
    setState(() => _picking = true);
    try {
      final photo = await pick(source);
      if (photo == null) return;
      try {
        // Downscaled like a receipt; from here on it is in memory only.
        final bytes = await prepare(photo);
        if (!mounted) return;
        setState(() {
          _newCover = bytes;
          _removeCover = false;
        });
      } finally {
        await discard(photo);
      }
    } on ApiException catch (e) {
      if (mounted) showMessage(context, authErrorText(l10n, e));
    } on Exception {
      // No camera app, or the photo could not be read.
      if (mounted) showMessage(context, l10n.photoPickFailed);
    } finally {
      if (mounted) setState(() => _picking = false);
    }
  }

  void _clearCover() => setState(() {
    _newCover = null;
    _removeCover = widget.event?.coverUrl != null;
  });

  String? _dateProblem(AppLocalizations l10n) {
    final start = _start;
    if (start == null) return l10n.startDateRequired;
    return switch (checkEventDates(start, _end)) {
      null => null,
      DateProblem.outOfRange => l10n.datesOutOfRange,
      DateProblem.endBeforeStart => l10n.endBeforeStart,
      DateProblem.tooLong => l10n.dateSpanTooLong,
    };
  }

  /// Only the fields that differ from [event]; null clears one.
  Map<String, Object?> _changes(EventDetail event) {
    final name = _name.text.trim();
    final label = _location.text.trim();
    final location = label.isEmpty ? null : label;
    final pointChanged =
        _point != MapPoint.of(event.latitude, event.longitude);
    return {
      if (name != event.name) 'name': name,
      if (_start != event.startDate) 'start_date': wireDay(_start!),
      if (_end != event.endDate)
        'end_date': _end == null ? null : wireDay(_end!),
      if (_time != event.startTime) 'start_time': _time,
      if (location != event.locationLabel) 'location_label': location,
      // Both or neither.
      if (pointChanged) ...{
        'latitude': _point?.latitude,
        'longitude': _point?.longitude,
      },
    };
  }

  Future<void> _save() async {
    if (_picking) return;
    final l10n = AppLocalizations.of(context);
    final dateError = _dateProblem(l10n);
    setState(() => _dateError = dateError);
    final fieldsValid = formKey.currentState?.validate() ?? false;
    if (!fieldsValid || dateError != null) return;
    final api = ref.read(eventsApiProvider);
    final list = ref.read(eventListProvider.notifier);
    final event = widget.event;
    final cover = _newCover;
    final removeCover = _removeCover;
    EventDetail? created;
    String? coverProblem;

    // The event is saved by now: a failure here is reported, not thrown.
    Future<void> saveCover(String eventId) async {
      if (cover == null && !removeCover) return;
      try {
        if (cover != null) {
          await api.setCover(_groupId, eventId, cover);
        } else {
          await api.deleteCover(_groupId, eventId);
        }
      } on ApiException catch (e) {
        final what = cover != null
            ? l10n.coverUploadFailed
            : l10n.coverRemoveFailed;
        coverProblem = '$what\n${authErrorText(l10n, e)}';
      }
    }

    final ok = await submit(() async {
      if (event != null) {
        final changes = _changes(event);
        // The server refuses an empty change.
        if (changes.isNotEmpty) {
          await api.updateEvent(_groupId, event.id, changes);
        }
        await saveCover(event.id);
        return;
      }
      final label = _location.text.trim();
      final end = _end;
      created = await api.createEvent(
        _groupId,
        {
          'name': _name.text.trim(),
          'start_date': wireDay(_start!),
          if (end != null) 'end_date': wireDay(end),
          'start_time': ?_time,
          if (label.isNotEmpty) 'location_label': label,
          'latitude': ?_point?.latitude,
          'longitude': ?_point?.longitude,
        },
        attendees: _attendees == null
            ? null
            : [for (final id in _attendees!) AttendeeInput(id)],
      );
      await saveCover(created!.id);
    });
    if (!ok) return;
    await list.refresh();
    if (!mounted) return;
    if (coverProblem case final problem?) showMessage(context, problem);
    final newId = created?.id;
    if (newId != null) {
      context.pushReplacement(AppRoutes.event(newId));
    } else {
      Navigator.of(context).pop();
    }
  }

  Widget _row({
    required Key key,
    required IconData icon,
    required String label,
    required String value,
    required VoidCallback? onTap,
    VoidCallback? onClear,
  }) => Card(
    clipBehavior: Clip.antiAlias,
    child: ListTile(
      key: key,
      leading: Icon(icon),
      title: Text(label, style: AppTypography.labelLg),
      subtitle: Text(value),
      trailing: onClear == null
          ? const Icon(AppIcons.chevron)
          : IconButton(
              tooltip: AppLocalizations.of(context).clearValue(label),
              icon: const Icon(AppIcons.close),
              onPressed: onClear,
            ),
      onTap: busy ? null : onTap,
    ),
  );

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final creating = widget.event == null;
    final start = _start;
    final end = _end;
    final time = _time;
    final point = _point;
    final attendees = _attendees;
    final dateError = _dateError;
    final gap = SizedBox(height: tokens.spaceMd);
    final scaffold = Scaffold(
      appBar: AppBar(
        title: Text(creating ? l10n.createEventTitle : l10n.editEventTitle),
      ),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: EdgeInsets.all(tokens.pageMargin),
          child: Form(
            key: formKey,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_canEditCover) ...[
                  CoverField(
                    bytes: _newCover,
                    url: _removeCover ? null : widget.event?.coverUrl,
                    onPick: busy || _picking ? null : _pickCover,
                    onRemove: busy || _picking ? null : _clearCover,
                  ),
                  gap,
                ],
                AuthTextField(
                  label: l10n.eventNameLabel,
                  controller: _name,
                  validator: (v) =>
                      isValidEventText(v ?? '', kEventNameMaxLength)
                      ? null
                      : l10n.eventNameInvalid,
                ),
                gap,
                _row(
                  key: const Key('start-date'),
                  icon: AppIcons.calendar,
                  label: l10n.startDateLabel,
                  value: start == null
                      ? l10n.notSet
                      : formatJalaliDay(l10n, start),
                  onTap: () => _pickDate(end: false),
                ),
                gap,
                _row(
                  key: const Key('end-date'),
                  icon: AppIcons.calendar,
                  label: l10n.endDateLabel,
                  value: end == null
                      ? l10n.notSet
                      : formatJalaliDay(l10n, end),
                  onTap: () => _pickDate(end: true),
                  onClear: end == null
                      ? null
                      : () => setState(() {
                          _end = null;
                          _dateError = null;
                        }),
                ),
                if (dateError != null) ...[
                  gap,
                  Text(
                    dateError,
                    style: AppTypography.bodySm.copyWith(color: scheme.error),
                  ),
                ],
                gap,
                _row(
                  key: const Key('start-time'),
                  icon: AppIcons.time,
                  label: l10n.startTimeLabel,
                  value: time == null ? l10n.notSet : localDigits(l10n, time),
                  onTap: _pickTime,
                  onClear: time == null
                      ? null
                      : () => setState(() => _time = null),
                ),
                gap,
                AuthTextField(
                  label: l10n.eventLocationLabel,
                  controller: _location,
                  validator: (v) {
                    final text = (v ?? '').trim();
                    return text.isEmpty ||
                            isValidEventText(text, kLocationLabelMaxLength)
                        ? null
                        : l10n.eventLocationInvalid;
                  },
                ),
                if (AppConfig.isMapConfigured || point != null) ...[
                  gap,
                  _row(
                    key: const Key('map-point'),
                    icon: AppIcons.map,
                    label: l10n.mapPointLabel,
                    value: point == null ? l10n.notSet : l10n.mapPointSet,
                    onTap: AppConfig.isMapConfigured ? _pickPoint : null,
                    onClear: point == null
                        ? null
                        : () => setState(() => _point = null),
                  ),
                ],
                if (creating) ...[
                  gap,
                  _row(
                    key: const Key('attendees'),
                    icon: AppIcons.group,
                    label: l10n.attendeesSection,
                    value: attendees == null
                        ? l10n.attendeesEveryone
                        : l10n.attendeesSelected(attendees.length),
                    onTap: _pickAttendees,
                  ),
                ],
                if (error != null) ...[gap, AuthErrorBanner(error: error!)],
                SizedBox(height: tokens.spaceXl),
                AuthSubmitButton(
                  label: creating ? l10n.createEventButton : l10n.saveButton,
                  busy: busy,
                  onPressed: _save,
                ),
              ],
            ),
          ),
        ),
      ),
    );
    // Leaving in the middle of a save would hide how it ended.
    return PopScope(canPop: !busy, child: scaffold);
  }
}
