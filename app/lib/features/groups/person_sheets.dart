import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/group_models.dart';
import '../../core/weight.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import '../profile/profile_edit_screen.dart' show displayNameValidator;
import 'group_widgets.dart';
import 'permissions.dart';

/// Shows [sheet] over the group screen.
Future<void> showPersonSheet(BuildContext context, Widget sheet) =>
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      useRootNavigator: true,
      // The inputs are filled with surface-container-low: keep them visible.
      backgroundColor: Theme.of(context).colorScheme.surfaceContainerLowest,
      builder: (context) => Padding(
        padding: EdgeInsets.only(
          bottom: MediaQuery.viewInsetsOf(context).bottom,
        ),
        child: SingleChildScrollView(child: sheet),
      ),
    );

class _SheetForm extends StatelessWidget {
  const _SheetForm({
    required this.formKey,
    required this.title,
    required this.children,
  });

  final GlobalKey<FormState> formKey;
  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.all(tokens.spaceXl),
      child: Form(
        key: formKey,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(title, style: AppTypography.headlineMd),
            for (final child in children) ...[
              SizedBox(height: tokens.spaceLg),
              child,
            ],
          ],
        ),
      ),
    );
  }
}

/// A new person without an account; the caller becomes the guardian.
class AddDependentSheet extends ConsumerStatefulWidget {
  const AddDependentSheet({required this.groupId, super.key});

  final String groupId;

  @override
  ConsumerState<AddDependentSheet> createState() => _AddDependentSheetState();
}

class _AddDependentSheetState extends ConsumerState<AddDependentSheet>
    with AuthFormState<AddDependentSheet> {
  final _name = TextEditingController();
  int? _weight = kDefaultWeight;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Future<void> _add() async {
    final api = ref.read(groupsApiProvider);
    final ok = await submit(() async {
      await api.createDependent(
        widget.groupId,
        displayName: _name.text.trim(),
        weightPermille: _weight!,
      );
    });
    if (ok && mounted) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return _SheetForm(
      formKey: formKey,
      title: l10n.addDependent,
      children: [
        AuthTextField(
          label: l10n.personNameLabel,
          controller: _name,
          validator: (v) => displayNameValidator(l10n, v),
        ),
        WeightPicker(
          label: l10n.weightLabel,
          initialValue: kDefaultWeight,
          onChanged: (value) => _weight = value,
        ),
        if (error != null) AuthErrorBanner(error: error!),
        AuthSubmitButton(
          label: l10n.addDependentButton,
          busy: busy,
          onPressed: _add,
        ),
      ],
    );
  }
}

/// Only the fields [permissions] allows; only what changed is sent.
class EditPersonSheet extends ConsumerStatefulWidget {
  const EditPersonSheet({
    required this.groupId,
    required this.person,
    required this.people,
    required this.permissions,
    required this.myPersonId,
    required this.isAdmin,
    super.key,
  });

  final String groupId;
  final Person person;
  final List<Person> people;
  final PersonPermissions permissions;

  /// The caller, for the bearers they may choose.
  final String myPersonId;
  final bool isAdmin;

  @override
  ConsumerState<EditPersonSheet> createState() => _EditPersonSheetState();
}

class _EditPersonSheetState extends ConsumerState<EditPersonSheet>
    with AuthFormState<EditPersonSheet> {
  late final _name = TextEditingController(
    text: widget.person.displayName ?? '',
  );
  late int? _weight = widget.person.weightPermille;
  late String _bearer = widget.person.bearerPersonId;
  late bool _admin = widget.person.role == GroupRole.admin;
  late String? _guardian = widget.person.guardianPersonId;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  bool get _guardianChanged =>
      widget.permissions.guardian &&
      _guardian != widget.person.guardianPersonId;

  List<Person> get _bearers => eligibleBearers(
    widget.person,
    widget.people,
    myPersonId: widget.myPersonId,
    isAdmin: widget.isAdmin,
    guardianPersonId: _guardian,
  );

  /// A new guardian takes the share over, as the server does; when they do not
  /// pay their own, their bearer does.
  void _setGuardian(String id) => setState(() {
    _guardian = id;
    if (!_guardianChanged) {
      _bearer = widget.person.bearerPersonId;
      return;
    }
    final options = _bearers;
    _bearer = options.any((p) => p.id == id) || options.isEmpty
        ? id
        : options.first.id;
  });

  Map<String, Object> _changes() {
    final person = widget.person;
    final may = widget.permissions;
    final name = _name.text.trim();
    final role = _admin ? GroupRole.admin : GroupRole.member;
    return {
      if (may.name && name != person.displayName) 'display_name': name,
      if (may.weight && _weight != person.weightPermille)
        'weight_permille': _weight!,
      // Only a real change: an admin may not repeat another member's bearer.
      // Without one, a new guardian's payer takes over on the server.
      if (may.bearer && _bearer != person.bearerPersonId)
        'bearer_person_id': _bearer,
      if (may.role && role != person.role) 'role': role.name,
      if (_guardianChanged) 'guardian_person_id': _guardian!,
    };
  }

  Future<void> _save() async {
    final api = ref.read(groupsApiProvider);
    final ok = await submit(() async {
      final changes = _changes();
      // The server refuses an empty change.
      if (changes.isEmpty) return;
      await api.updatePerson(widget.groupId, widget.person.id, changes);
    });
    if (ok && mounted) Navigator.of(context).pop();
  }

  /// A drop-down over [options]; nothing is selected when [value] is not one.
  Widget _picker({
    required Key key,
    required String label,
    required String? value,
    required List<Person> options,
    required String Function(Person) text,
    required ValueChanged<String> onChanged,
  }) => DropdownButtonFormField<String>(
    key: key,
    isExpanded: true,
    initialValue: options.any((p) => p.id == value) ? value : null,
    decoration: InputDecoration(labelText: label),
    items: [
      for (final option in options)
        DropdownMenuItem(
          value: option.id,
          child: Text(text(option), overflow: TextOverflow.ellipsis),
        ),
    ],
    onChanged: (id) {
      if (id != null) onChanged(id);
    },
  );

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final person = widget.person;
    final may = widget.permissions;
    return _SheetForm(
      formKey: formKey,
      title: l10n.editPersonTitle(personName(l10n, person)),
      children: [
        if (may.name)
          AuthTextField(
            label: l10n.personNameLabel,
            controller: _name,
            validator: (v) => displayNameValidator(l10n, v),
          ),
        if (may.weight)
          WeightPicker(
            label: l10n.weightLabel,
            initialValue: person.weightPermille,
            onChanged: (value) => _weight = value,
          ),
        if (may.bearer) ...[
          // A new guardian brings other options: start the field afresh.
          KeyedSubtree(
            key: ValueKey(_guardian),
            child: _picker(
              key: const Key('bearer-picker'),
              label: l10n.bearerLabel,
              value: _bearer,
              options: _bearers,
              text: (p) =>
                  p.id == person.id ? l10n.bearerSelf : personName(l10n, p),
              onChanged: (id) => _bearer = id,
            ),
          ),
          if (bearsMembers(person, widget.people)) Text(l10n.bearerLocked),
        ],
        if (may.guardian)
          _picker(
            key: const Key('guardian-picker'),
            label: l10n.guardianLabel,
            value: _guardian,
            options: eligibleGuardians(
              person,
              widget.people,
              myPersonId: widget.myPersonId,
              isAdmin: widget.isAdmin,
            ),
            text: (p) => personName(l10n, p),
            onChanged: _setGuardian,
          ),
        if (may.role)
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(l10n.adminToggle),
            value: _admin,
            onChanged: (value) => setState(() => _admin = value),
          ),
        if (error != null) AuthErrorBanner(error: error!),
        AuthSubmitButton(label: l10n.saveButton, busy: busy, onPressed: _save),
      ],
    );
  }
}
