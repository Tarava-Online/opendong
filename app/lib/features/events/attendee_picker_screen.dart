import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import '../groups/group_widgets.dart';
import '../groups/households.dart';
import 'event_format.dart';

/// Chooses who attends, by household. Pops the chosen person ids; with [save]
/// the choice is stored first and a refusal is shown here.
class AttendeePickerScreen extends ConsumerStatefulWidget {
  const AttendeePickerScreen({
    required this.groupId,
    this.initial,
    this.save,
    super.key,
  });

  final String groupId;

  /// Null selects everyone.
  final Set<String>? initial;

  /// Receives the chosen ids in the order of the people list.
  final Future<void> Function(List<String> ids, List<Person> people)? save;

  @override
  ConsumerState<AttendeePickerScreen> createState() =>
      _AttendeePickerScreenState();
}

class _AttendeePickerScreenState extends ConsumerState<AttendeePickerScreen> {
  List<Person>? _people;
  Set<String> _selected = {};
  ApiException? _loadError;
  ApiException? _saveError;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (_loadError != null) setState(() => _loadError = null);
    try {
      final people = await ref.read(groupsApiProvider).people(widget.groupId);
      if (!mounted) return;
      final initial = widget.initial;
      setState(() {
        _people = people;
        _selected = {
          for (final p in people)
            if (initial == null || initial.contains(p.id)) p.id,
        };
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _loadError = e);
    }
  }

  Future<void> _done(List<Person> people) async {
    if (_busy) return;
    final ids = [
      for (final p in people)
        if (_selected.contains(p.id)) p.id,
    ];
    setState(() {
      _busy = true;
      _saveError = null;
    });
    try {
      await widget.save?.call(ids, people);
      if (mounted) Navigator.of(context).pop(ids.toSet());
    } on ApiException catch (e) {
      if (mounted) setState(() => _saveError = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final people = _people;
    final loadError = _loadError;
    final saveError = _saveError;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.attendeePickerTitle)),
      body: SafeArea(
        child: people == null
            ? Center(
                child: loadError == null
                    ? const CircularProgressIndicator()
                    : Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(eventErrorText(l10n, loadError)),
                          TextButton(
                            onPressed: _load,
                            child: Text(l10n.retryButton),
                          ),
                        ],
                      ),
              )
            : Column(
                children: [
                  Padding(
                    padding: EdgeInsets.symmetric(
                      horizontal: tokens.pageMargin,
                    ),
                    child: Row(
                      children: [
                        Expanded(
                          child: Text(
                            l10n.attendeesSelected(_selected.length),
                            style: AppTypography.labelLg,
                          ),
                        ),
                        TextButton(
                          onPressed: () => setState(
                            () => _selected = {for (final p in people) p.id},
                          ),
                          child: Text(l10n.selectAll),
                        ),
                        TextButton(
                          onPressed: () => setState(() => _selected = {}),
                          child: Text(l10n.selectNone),
                        ),
                      ],
                    ),
                  ),
                  Expanded(
                    child: SingleChildScrollView(
                      padding: EdgeInsets.all(tokens.pageMargin),
                      child: Column(
                        children: [
                          for (final household in groupHouseholds(people))
                            Card(
                              margin: EdgeInsets.only(bottom: tokens.spaceMd),
                              clipBehavior: Clip.antiAlias,
                              child: Column(
                                children: [
                                  for (final person in household.everyone)
                                    CheckboxListTile(
                                      key: Key('pick-${person.id}'),
                                      tileColor:
                                          person.id == household.bearer.id
                                          ? scheme.surfaceContainer
                                          : null,
                                      controlAffinity:
                                          ListTileControlAffinity.leading,
                                      title: Text(personName(l10n, person)),
                                      subtitle: Text(
                                        l10n.weightSummary(
                                          weightText(
                                            l10n,
                                            person.weightPermille,
                                          ),
                                        ),
                                      ),
                                      value: _selected.contains(person.id),
                                      onChanged: (on) => setState(() {
                                        if (on ?? false) {
                                          _selected.add(person.id);
                                        } else {
                                          _selected.remove(person.id);
                                        }
                                      }),
                                    ),
                                ],
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                  Padding(
                    padding: EdgeInsets.all(tokens.pageMargin),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        if (saveError != null) ...[
                          AuthErrorBanner(
                            error: saveError,
                            // Attendees are saved with their overrides.
                            message:
                                saveError.code == ApiErrorCode.bearerNotAllowed
                                ? l10n.errorOverrideBearerNotAllowed
                                : null,
                          ),
                          SizedBox(height: tokens.spaceMd),
                        ],
                        AuthSubmitButton(
                          label: l10n.saveButton,
                          busy: _busy,
                          onPressed: () => _done(people),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
      ),
    );
  }
}
