import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../api/group_models.dart';
import '../../core/weight.dart';
import '../../events/event_logic.dart';
import '../../events/event_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../auth/auth_widgets.dart';
import '../groups/group_widgets.dart';
import 'event_format.dart';
import 'event_widgets.dart';

/// One attendance's weight and bearer for this event. "Group value" removes the
/// override.
class AttendeeSheet extends ConsumerStatefulWidget {
  const AttendeeSheet({
    required this.groupId,
    required this.eventId,
    required this.attendee,
    required this.name,
    required this.bearerName,
    required this.people,
    required this.myPersonId,
    super.key,
  });

  final String groupId;
  final String eventId;

  /// The caller, who may always volunteer as the bearer.
  final String? myPersonId;
  final EventAttendee attendee;
  final String name;

  /// Who pays now (the effective bearer).
  final String bearerName;
  final List<Person> people;

  @override
  ConsumerState<AttendeeSheet> createState() => _AttendeeSheetState();
}

class _AttendeeSheetState extends ConsumerState<AttendeeSheet>
    with AuthFormState<AttendeeSheet> {
  /// The drop-down value that stands for "no override".
  static const String _groupValue = '';

  late bool _ownWeight = widget.attendee.weightOverridePermille != null;
  late int? _weight = widget.attendee.weightPermille;
  late String? _bearer = widget.attendee.bearerOverridePersonId;

  Map<String, Object?> _changes() {
    final attendee = widget.attendee;
    final weight = _ownWeight ? _weight : null;
    return {
      if (weight != attendee.weightOverridePermille) 'weight_permille': weight,
      if (_bearer != attendee.bearerOverridePersonId)
        'bearer_person_id': _bearer,
    };
  }

  Future<void> _save() async {
    final api = ref.read(eventsApiProvider);
    final ok = await submit(() async {
      final changes = _changes();
      // The server refuses an empty change.
      if (changes.isEmpty) return;
      await api.updateAttendee(
        widget.groupId,
        widget.eventId,
        widget.attendee.personId,
        changes,
      );
    });
    if (ok && mounted) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final bearers = overrideBearers(
      widget.people,
      personId: widget.attendee.personId,
      myPersonId: widget.myPersonId,
      current: widget.attendee.bearerOverridePersonId,
    );
    final bearer = _bearer;
    return SheetForm(
      formKey: formKey,
      title: l10n.editAttendeeTitle(widget.name),
      children: [
        Text(
          '${l10n.weightSummary(weightText(l10n, widget.attendee.weightPermille))}'
          ' • ${l10n.paidBy(widget.bearerName)}',
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(l10n.weightOverrideToggle),
          value: _ownWeight,
          onChanged: (value) => setState(() => _ownWeight = value),
        ),
        if (_ownWeight)
          WeightPicker(
            label: l10n.weightLabel,
            initialValue: widget.attendee.weightPermille,
            onChanged: (value) => _weight = value,
          ),
        DropdownButtonFormField<String>(
          key: const Key('event-bearer-picker'),
          isExpanded: true,
          // Nothing is selected when the stored bearer is no longer eligible.
          initialValue: bearer == null
              ? _groupValue
              : bearers.any((p) => p.id == bearer)
              ? bearer
              : null,
          decoration: InputDecoration(labelText: l10n.bearerLabel),
          items: [
            DropdownMenuItem(
              value: _groupValue,
              child: Text(l10n.useGroupValue),
            ),
            for (final person in bearers)
              DropdownMenuItem(
                value: person.id,
                child: Text(
                  personName(l10n, person),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
          ],
          onChanged: (id) {
            if (id != null) _bearer = id == _groupValue ? null : id;
          },
        ),
        if (error != null)
          AuthErrorBanner(
            error: error!,
            // The code's usual text is about a member's own payer.
            message: error!.code == ApiErrorCode.bearerNotAllowed
                ? l10n.errorOverrideBearerNotAllowed
                : null,
          ),
        AuthSubmitButton(label: l10n.saveButton, busy: busy, onPressed: _save),
      ],
    );
  }
}

/// Adds a guest, or changes [guest].
class GuestSheet extends ConsumerStatefulWidget {
  const GuestSheet({
    required this.groupId,
    required this.eventId,
    required this.sponsors,
    this.guest,
    super.key,
  });

  final String groupId;
  final String eventId;

  /// Attending eligible bearers.
  final List<Person> sponsors;
  final EventGuest? guest;

  @override
  ConsumerState<GuestSheet> createState() => _GuestSheetState();
}

class _GuestSheetState extends ConsumerState<GuestSheet>
    with AuthFormState<GuestSheet> {
  late final _name = TextEditingController(text: widget.guest?.displayName);
  late int? _weight = widget.guest?.weightPermille ?? kDefaultWeight;
  late GuestMode _mode = widget.guest?.mode ?? GuestMode.self;
  late String? _sponsor = widget.guest?.sponsorPersonId;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final api = ref.read(eventsApiProvider);
    final guest = widget.guest;
    final ok = await submit(() async {
      final name = _name.text.trim();
      final sponsor = _mode == GuestMode.sponsor ? _sponsor : null;
      if (guest == null) {
        await api.createGuest(
          widget.groupId,
          widget.eventId,
          displayName: name,
          weightPermille: _weight!,
          mode: _mode,
          sponsorPersonId: sponsor,
        );
        return;
      }
      final modeChanged = _mode != guest.mode;
      final changes = <String, Object?>{
        if (name != guest.displayName) 'display_name': name,
        if (_weight != guest.weightPermille) 'weight_permille': _weight,
        if (modeChanged) 'mode': _mode.name,
        // Leaving `sponsor` clears it on the server.
        if (sponsor != null &&
            (modeChanged || sponsor != guest.sponsorPersonId))
          'sponsor_person_id': sponsor,
      };
      if (changes.isEmpty) return;
      await api.updateGuest(widget.groupId, widget.eventId, guest.id, changes);
    });
    if (ok && mounted) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return SheetForm(
      formKey: formKey,
      title: widget.guest == null
          ? l10n.addGuest
          : l10n.editGuestTitle(widget.guest!.displayName),
      children: [
        AuthTextField(
          label: l10n.guestNameLabel,
          controller: _name,
          validator: (v) => isValidEventText(v ?? '', kEventNameMaxLength)
              ? null
              : l10n.displayNameInvalid,
        ),
        WeightPicker(
          label: l10n.weightLabel,
          initialValue: widget.guest?.weightPermille ?? kDefaultWeight,
          onChanged: (value) => _weight = value,
        ),
        Wrap(
          spacing: tokens.spaceSm,
          children: [
            for (final mode in GuestMode.values)
              ChoiceChip(
                key: Key('mode-${mode.name}'),
                label: Text(guestModeLabel(l10n, mode)),
                selected: _mode == mode,
                onSelected: (_) => setState(() => _mode = mode),
              ),
          ],
        ),
        if (_mode == GuestMode.sponsor) ...[
          DropdownButtonFormField<String>(
            key: const Key('sponsor-picker'),
            isExpanded: true,
            initialValue: widget.sponsors.any((p) => p.id == _sponsor)
                ? _sponsor
                : null,
            decoration: InputDecoration(labelText: l10n.sponsorLabel),
            items: [
              for (final person in widget.sponsors)
                DropdownMenuItem(
                  value: person.id,
                  child: Text(
                    personName(l10n, person),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
            ],
            onChanged: (id) => _sponsor = id,
            validator: (id) => id == null ? l10n.sponsorRequired : null,
          ),
          if (widget.sponsors.isEmpty) Text(l10n.noEligibleSponsor),
        ],
        if (error != null) AuthErrorBanner(error: error!),
        AuthSubmitButton(label: l10n.saveButton, busy: busy, onPressed: _save),
      ],
    );
  }
}
