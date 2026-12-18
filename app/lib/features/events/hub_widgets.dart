import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/event_models.dart';
import '../../api/group_models.dart';
import '../../core/jalali_format.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../../events/event_logic.dart';
import '../groups/group_widgets.dart';
import 'event_format.dart';
import 'event_widgets.dart';

/// Who sees the event. Its place is opened from the map tab.
class PrivacyStrip extends StatelessWidget {
  const PrivacyStrip({required this.attendeeCount, super.key});

  final int attendeeCount;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      padding: EdgeInsets.symmetric(horizontal: tokens.spaceMd),
      constraints: const BoxConstraints(minHeight: 40),
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(tokens.radiusFull),
        border: Border.all(color: scheme.outlineVariant),
      ),
      child: Row(
        children: [
          Icon(AppIcons.lock, size: 16, color: scheme.secondary),
          SizedBox(width: tokens.spaceXs),
          Expanded(
            child: Text(
              l10n.privateStrip(localDigits(l10n, '$attendeeCount')),
              style: AppTypography.bodySm.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// The four parts of an event. Expenses are on this screen, chat opens its own
/// screen, the gallery opens the shared files, the map opens the phone's map
/// app (without a place: the way to set one, or the reason).
class HubTabs extends StatelessWidget {
  const HubTabs({
    required this.onMap,
    this.onChat,
    this.onGallery,
    this.unreadMessages = 0,
    this.newFiles = 0,
    super.key,
  });

  /// Messages not read yet, on the chat tab.
  final int unreadMessages;

  /// Shared files not seen yet, on the gallery tab.
  final int newFiles;

  /// Null keeps the gallery tab disabled ("coming soon").
  final VoidCallback? onGallery;

  final VoidCallback onMap;

  /// Null keeps the chat tab disabled ("coming soon").
  final VoidCallback? onChat;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      padding: EdgeInsets.all(tokens.spaceXs),
      decoration: BoxDecoration(
        color: scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(tokens.radiusFull),
      ),
      child: Row(
        children: [
          _tab(context, 'expenses', l10n.expensesTile, selected: true),
          _tab(
            context,
            'chat',
            l10n.chatTile,
            note: onChat == null ? l10n.comingSoon : null,
            badge: unreadMessages == 0
                ? null
                : NewsBadge.messages(unreadMessages),
            onTap: onChat,
          ),
          _tab(
            context,
            'gallery',
            l10n.galleryTile,
            note: onGallery == null ? l10n.comingSoon : null,
            badge: newFiles == 0 ? null : NewsBadge.files(newFiles),
            onTap: onGallery,
          ),
          _tab(context, 'map', l10n.tabMap, onTap: onMap),
        ],
      ),
    );
  }

  Widget _tab(
    BuildContext context,
    String id,
    String label, {
    bool selected = false,
    String? note,
    Widget? badge,
    VoidCallback? onTap,
  }) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final enabled = selected || onTap != null;
    final color = selected
        ? scheme.onPrimary
        : enabled
        ? scheme.onSurfaceVariant
        : scheme.onSurfaceVariant.withValues(alpha: 0.55);
    return Expanded(
      child: Semantics(
        button: true,
        selected: selected,
        enabled: enabled,
        child: Material(
          color: selected ? scheme.primary : Colors.transparent,
          borderRadius: BorderRadius.circular(tokens.radiusFull),
          child: InkWell(
            key: Key('tab-$id'),
            borderRadius: BorderRadius.circular(tokens.radiusFull),
            onTap: onTap,
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: 44),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          label,
                          style: AppTypography.labelSm.copyWith(color: color),
                        ),
                        if (badge != null) ...[
                          SizedBox(width: tokens.spaceXs),
                          badge,
                        ],
                      ],
                    ),
                  ),
                  if (note != null)
                    FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Text(
                        note,
                        style: AppTypography.labelSm.copyWith(
                          color: color,
                          fontSize: 9,
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// One card of the attendee strip: a round picture and two lines.
class StripChip extends StatelessWidget {
  const StripChip({
    required this.leading,
    required this.title,
    required this.subtitle,
    this.onTap,
    super.key,
  });

  final Widget leading;
  final String title;
  final String subtitle;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Material(
      color: scheme.surfaceContainerLowest,
      shape: RoundedRectangleBorder(
        side: BorderSide(color: scheme.outlineVariant),
        borderRadius: BorderRadius.circular(tokens.radiusXl),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: EdgeInsets.symmetric(
            horizontal: tokens.spaceMd,
            vertical: tokens.spaceSm,
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              SizedBox.square(
                dimension: 32,
                child: FittedBox(child: leading),
              ),
              SizedBox(width: tokens.spaceSm),
              Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: AppTypography.labelSm),
                  Text(
                    subtitle,
                    style: AppTypography.bodySm.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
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

/// A round placeholder with the first letter of a name.
class InitialAvatar extends StatelessWidget {
  const InitialAvatar({required this.name, super.key});

  final String name;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return ExcludeSemantics(
      child: CircleAvatar(
        radius: 20,
        backgroundColor: scheme.primaryContainer,
        foregroundColor: scheme.onPrimaryContainer,
        child: Text(
          name.isEmpty ? '' : String.fromCharCode(name.runes.first),
          style: AppTypography.titleMd.copyWith(
            color: scheme.onPrimaryContainer,
          ),
        ),
      ),
    );
  }
}

/// Households and then guests, side by side.
class AttendeeStrip extends ConsumerWidget {
  const AttendeeStrip({
    required this.event,
    required this.people,
    required this.nameOf,
    required this.onHousehold,
    required this.onAddGuest,
    required this.onEditGuest,
    required this.onRemoveGuest,
    required this.busy,
    super.key,
  });

  final EventDetail event;
  final List<Person> people;
  final String Function(String personId) nameOf;
  final void Function(AttendeeHousehold household) onHousehold;

  /// Null when guests may not be changed.
  final VoidCallback? onAddGuest;
  final void Function(EventGuest guest)? onEditGuest;
  final void Function(EventGuest guest)? onRemoveGuest;
  final bool busy;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final chips = <Widget>[
      for (final household in groupAttendees(event.attendees))
        _household(context, household),
      for (final guest in event.guests) _guest(context, guest),
      if (onAddGuest != null)
        StripChip(
          leading: const CircleAvatar(
            radius: 20,
            child: Icon(AppIcons.personAdd),
          ),
          title: l10n.addGuest,
          subtitle: event.guests.isEmpty ? l10n.noGuests : '',
          onTap: busy ? null : onAddGuest,
        ),
    ];
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Row(
        children: [
          for (final chip in chips) ...[chip, SizedBox(width: tokens.spaceSm)],
        ],
      ),
    );
  }

  Widget _household(BuildContext context, AttendeeHousehold household) {
    final l10n = AppLocalizations.of(context);
    final bearerId = household.bearerPersonId;
    final first = household.attendees.first;
    final lead = household.bearerAttends ? bearerId : first.personId;
    final name = nameOf(lead);
    final others = household.attendees.length - 1;
    final weight = household.attendees.fold(
      0,
      (sum, a) => sum + a.weightPermille,
    );
    final person = people.where((p) => p.id == lead).firstOrNull;
    return StripChip(
      key: Key('event-household-$bearerId'),
      leading: person?.avatarUrl == null
          ? InitialAvatar(name: name)
          : PersonAvatar(person: person!),
      title: others == 0
          ? name
          : l10n.householdPlus(localDigits(l10n, '$others'), name),
      subtitle: household.bearerAttends
          ? l10n.householdShares(weightText(l10n, weight))
          : l10n.paidBy(nameOf(bearerId)),
      onTap: () => onHousehold(household),
    );
  }

  Widget _guest(BuildContext context, EventGuest guest) {
    final l10n = AppLocalizations.of(context);
    final sponsor = guest.sponsorPersonId;
    final chip = StripChip(
      key: Key('guest-${guest.id}'),
      leading: InitialAvatar(name: guest.displayName),
      title: l10n.guestTag(guest.displayName),
      subtitle: [
        l10n.weightSummary(weightText(l10n, guest.weightPermille)),
        sponsor == null
            ? guestModeLabel(l10n, guest.mode)
            : l10n.paidBy(nameOf(sponsor)),
      ].join(' • '),
    );
    if (onEditGuest == null) return chip;
    return PopupMenuButton<bool>(
      tooltip: l10n.guestMenu(guest.displayName),
      enabled: !busy,
      onSelected: (remove) =>
          remove ? onRemoveGuest!(guest) : onEditGuest!(guest),
      itemBuilder: (context) => [
        PopupMenuItem(value: false, child: Text(l10n.editPerson)),
        PopupMenuItem(value: true, child: Text(l10n.removeGuest)),
      ],
      child: IgnorePointer(child: chip),
    );
  }
}

/// The people of one household. Pops with the attendee to change.
class HouseholdSheet extends StatelessWidget {
  const HouseholdSheet({
    required this.household,
    required this.nameOf,
    required this.editable,
    super.key,
  });

  final AttendeeHousehold household;
  final String Function(String personId) nameOf;
  final bool editable;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return SafeArea(
      child: SingleChildScrollView(
        padding: EdgeInsets.symmetric(vertical: tokens.spaceLg),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: EdgeInsets.symmetric(horizontal: tokens.spaceLg),
              child: Text(
                [
                  l10n.householdOf(nameOf(household.bearerPersonId)),
                  if (!household.bearerAttends) l10n.bearerAbsent,
                ].join(' • '),
                style: AppTypography.titleMd,
              ),
            ),
            for (final attendee in household.attendees) _row(context, attendee),
          ],
        ),
      ),
    );
  }

  Widget _row(BuildContext context, EventAttendee attendee) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final overridden =
        attendee.weightOverridePermille != null ||
        attendee.bearerOverridePersonId != null;
    final weight = l10n.weightSummary(
      weightText(l10n, attendee.weightPermille),
    );
    final pays = attendee.bearerPersonId == attendee.personId
        ? l10n.selfPays
        : l10n.paidBy(nameOf(attendee.bearerPersonId));
    return ListTile(
      key: Key('attendee-${attendee.personId}'),
      title: Text(nameOf(attendee.personId)),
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
      onTap: editable ? () => Navigator.of(context).pop(attendee) : null,
    );
  }
}

/// A title with its action at the end.
class HubSectionTitle extends StatelessWidget {
  const HubSectionTitle({required this.title, this.action, super.key});

  final Widget title;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.only(
        top: tokens.spaceLg,
        bottom: tokens.spaceSm,
      ),
      child: Row(
        children: [
          Expanded(child: title),
          ?action,
        ],
      ),
    );
  }
}

/// The phase, who organizes and when it starts.
class EventFacts extends StatelessWidget {
  const EventFacts({
    required this.event,
    required this.organizerName,
    super.key,
  });

  final EventDetail event;
  final String organizerName;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final style = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    final time = event.startTime;
    return Wrap(
      spacing: tokens.spaceSm,
      runSpacing: tokens.spaceXs,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        PhaseChip(phase: event.phase),
        Text(l10n.organizerIs(organizerName), style: style),
        if (time != null)
          Text(l10n.startsAt(localDigits(l10n, time)), style: style),
      ],
    );
  }
}
