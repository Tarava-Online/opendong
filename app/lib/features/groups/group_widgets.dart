import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/group_models.dart';
import '../../core/jalali_format.dart';
import '../../core/weight.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import '../profile/platform_services.dart';

/// Group name limit of the contract, in Unicode code points.
const int kGroupNameMaxLength = 64;

/// Control characters and the bidi overrides and isolates.
bool _forbiddenInName(int rune) =>
    rune < 0x20 ||
    (rune >= 0x7F && rune <= 0x9F) ||
    (rune >= 0x202A && rune <= 0x202E) ||
    (rune >= 0x2066 && rune <= 0x2069);

String? groupNameValidator(AppLocalizations l10n, String? value) {
  final name = (value ?? '').trim();
  if (name.isEmpty) return l10n.fieldRequired;
  return name.runes.length > kGroupNameMaxLength ||
          name.runes.any(_forbiddenInName)
      ? l10n.groupNameInvalid
      : null;
}

String personName(AppLocalizations l10n, Person person) =>
    person.displayName ?? l10n.deletedMember;

/// The name of the person [id]; an id the list does not know is never shown.
String personNameById(AppLocalizations l10n, List<Person> people, String id) {
  final person = people.where((p) => p.id == id).firstOrNull;
  return person == null ? l10n.someMember : personName(l10n, person);
}

/// The state of a request the caller sent.
String waitingText(
  AppLocalizations l10n,
  PersonBearerRequest request,
  List<Person> people,
) => l10n.bearerRequestWaiting(
  personNameById(l10n, people, request.toPersonId),
  formatDay(l10n, request.expiresAt),
);

String weightPresetLabel(AppLocalizations l10n, int permille) =>
    switch (permille) {
      1000 => l10n.weightAdult,
      750 => l10n.weightTeen,
      500 => l10n.weightChild,
      250 => l10n.weightToddler,
      _ => l10n.weightCustom,
    };

String weightText(AppLocalizations l10n, int permille) =>
    formatWeight(permille, persian: l10n.localeName == 'fa');

/// The Jalali day, on this phone's clock, of an instant such as an expiry.
String formatDay(AppLocalizations l10n, DateTime date) =>
    formatJalaliDay(l10n, date.toLocal());

/// The four named weights and, optionally, any other value in per mille. The
/// custom field validates with the surrounding [Form].
class WeightPicker extends StatefulWidget {
  const WeightPicker({
    required this.label,
    required this.initialValue,
    required this.onChanged,
    this.allowCustom = true,
    super.key,
  });

  final String label;
  final int initialValue;

  /// Null while the custom value is not valid.
  final ValueChanged<int?> onChanged;
  final bool allowCustom;

  @override
  State<WeightPicker> createState() => _WeightPickerState();
}

class _WeightPickerState extends State<WeightPicker> {
  late bool _custom = !kWeightPresets.contains(widget.initialValue);
  late int _preset = widget.initialValue;
  late final TextEditingController _text = TextEditingController(
    text: _custom ? '${widget.initialValue}' : '',
  );

  @override
  void initState() {
    super.initState();
    _text.addListener(() {
      if (_custom) widget.onChanged(parseWeight(_text.text));
    });
  }

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(widget.label, style: AppTypography.labelLg),
        SizedBox(height: tokens.spaceSm),
        Wrap(
          spacing: tokens.spaceSm,
          runSpacing: tokens.spaceXs,
          children: [
            for (final preset in kWeightPresets)
              ChoiceChip(
                label: Text(
                  '${weightPresetLabel(l10n, preset)} '
                  '${weightText(l10n, preset)}',
                ),
                selected: !_custom && _preset == preset,
                onSelected: (_) {
                  setState(() {
                    _custom = false;
                    _preset = preset;
                  });
                  widget.onChanged(preset);
                },
              ),
            if (widget.allowCustom)
              ChoiceChip(
                label: Text(l10n.weightCustom),
                selected: _custom,
                onSelected: (_) {
                  setState(() => _custom = true);
                  widget.onChanged(parseWeight(_text.text));
                },
              ),
          ],
        ),
        if (_custom) ...[
          SizedBox(height: tokens.spaceSm),
          AuthTextField(
            label: l10n.weightCustomLabel,
            controller: _text,
            ltr: true,
            keyboardType: TextInputType.number,
            validator: (v) =>
                parseWeight(v ?? '') == null ? l10n.weightInvalid : null,
          ),
        ],
      ],
    );
  }
}

/// A person's photo, or a placeholder. The URL is presigned and short-lived: a
/// failed load shows the placeholder until the list is fetched again.
class PersonAvatar extends ConsumerWidget {
  const PersonAvatar({required this.person, super.key});

  static const double _size = 40;

  final Person person;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final url = person.avatarUrl;
    final placeholder = ColoredBox(
      color: scheme.surfaceContainerHigh,
      child: Icon(AppIcons.profile, color: scheme.onSurfaceVariant),
    );
    return ExcludeSemantics(
      child: ClipOval(
        child: SizedBox.square(
          dimension: _size,
          child: url == null
              ? placeholder
              : Image(
                  image: ref.watch(avatarImageProvider)(url),
                  fit: BoxFit.cover,
                  // The error names the URL: it is not shown or logged.
                  errorBuilder: (context, error, stackTrace) => placeholder,
                ),
        ),
      ),
    );
  }
}

/// A small pill such as «مدیر».
class Pill extends StatelessWidget {
  const Pill({required this.label, super.key});

  final String label;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: scheme.secondaryContainer,
        borderRadius: BorderRadius.circular(tokens.radiusFull),
      ),
      child: Padding(
        padding: EdgeInsets.symmetric(horizontal: tokens.spaceSm),
        child: Text(
          label,
          style: AppTypography.labelSm.copyWith(
            color: scheme.onSecondaryContainer,
          ),
        ),
      ),
    );
  }
}
