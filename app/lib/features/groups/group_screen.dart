import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../billing/gift_providers.dart';
import '../../events/event_providers.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../auth/auth_widgets.dart';
import '../profile/profile_widgets.dart';
import 'bearer_cards.dart';
import 'gift_screen.dart';
import 'group_widgets.dart';
import 'households.dart';
import 'permissions.dart';
import 'person_sheets.dart';

/// The group that was current when the screen opened: its settings and people,
/// shown by household.
class GroupScreen extends ConsumerStatefulWidget {
  const GroupScreen({super.key});

  @override
  ConsumerState<GroupScreen> createState() => _GroupScreenState();
}

class _GroupScreenState extends ConsumerState<GroupScreen> {
  late Group _group;
  List<Person>? _people;

  /// The requests that wait for the caller's answer.
  List<BearerRequest> _incoming = const [];
  ApiException? _loadError;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    // The route is only open while there is a current group.
    _group = ref.read(currentGroupProvider)!;
    _load();
  }

  GroupsController get _controller =>
      ref.read(groupsControllerProvider.notifier);

  Future<void> _load() async {
    final api = ref.read(groupsApiProvider);
    try {
      final group = await api.group(_group.id);
      final people = await api.people(_group.id);
      final incoming = await _loadIncoming();
      if (!mounted) return;
      _controller.replace(group);
      setState(() {
        _group = group;
        _people = people;
        _incoming = incoming;
        _loadError = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == ApiErrorCode.notFound) {
        // Removed from the group meanwhile.
        final controller = _controller;
        showApiError(context, e);
        context.go(AppRoutes.events);
        await controller.refresh();
        return;
      }
      setState(() => _loadError = e);
    }
  }

  /// The group is usable without them (also on a server that does not have
  /// them yet), so a failure keeps what is shown.
  Future<List<BearerRequest>> _loadIncoming() async {
    try {
      final requests = await ref
          .read(groupsApiProvider)
          .listBearerRequests(_group.id);
      return requests.incoming;
    } on ApiException {
      return _incoming;
    }
  }

  /// Runs a change, then shows the group as the server now has it (also after
  /// a failure: someone else may have changed it).
  Future<void> _change(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    }
    if (!mounted) return;
    await _load();
    if (mounted) setState(() => _busy = false);
  }

  Future<void> _rename() async {
    await showDialog<void>(
      context: context,
      builder: (context) => _RenameDialog(group: _group),
    );
    if (mounted) await _load();
  }

  Future<void> _pickCustodian(List<Person> people) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(groupsApiProvider);
    // A record, so that "nobody" differs from closing the dialog.
    final choice = await showDialog<({String? id})>(
      context: context,
      builder: (context) {
        Widget option(String? id, String label) => SimpleDialogOption(
          onPressed: () => Navigator.of(context).pop((id: id)),
          child: Row(
            children: [
              Expanded(child: Text(label)),
              if (id == _group.custodianPersonId) const Icon(AppIcons.check),
            ],
          ),
        );
        return SimpleDialog(
          title: Text(l10n.custodianLabel),
          children: [
            option(null, l10n.custodianNone),
            for (final person in activeMembers(people))
              option(person.id, personName(l10n, person)),
          ],
        );
      },
    );
    if (choice == null || choice.id == _group.custodianPersonId || !mounted) {
      return;
    }
    await _change(() async {
      await api.updateGroup(_group.id, {'custodian_person_id': choice.id});
    });
  }

  Future<void> _addDependent() async {
    await showPersonSheet(
      context,
      AddDependentSheet(
        groupId: _group.id,
        people: _people ?? const [],
        myPersonId: _group.myPersonId,
        isAdmin: _group.isAdmin,
      ),
    );
    if (mounted) await _load();
  }

  Future<void> _edit(Person person, PersonPermissions permissions) async {
    await showPersonSheet(
      context,
      EditPersonSheet(
        groupId: _group.id,
        person: person,
        people: _people ?? const [],
        permissions: permissions,
        myPersonId: _group.myPersonId,
        isAdmin: _group.isAdmin,
      ),
    );
    if (mounted) await _load();
  }

  Future<void> _remove(Person person) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(groupsApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.removePersonQuestion(personName(l10n, person)),
      body: person.isMember ? l10n.removeMemberNote : null,
      confirmLabel: l10n.removePerson,
    );
    if (confirmed && mounted) {
      await _change(() => api.removePerson(_group.id, person.id));
    }
  }

  Future<void> _cancelRequest(PersonBearerRequest request) {
    final api = ref.read(groupsApiProvider);
    return _change(() => api.cancelBearerRequest(_group.id, request.id));
  }

  Future<void> _answer(BearerRequest request, {required bool accept}) {
    final api = ref.read(groupsApiProvider);
    return _change(() async {
      if (!accept) return api.declineBearerRequest(_group.id, request.id);
      await api.acceptBearerRequest(_group.id, request.id);
      _reloadEvents();
    });
  }

  /// Who pays decides which open events the caller sees.
  void _reloadEvents() {
    if (mounted) ref.invalidate(eventListProvider);
  }

  Future<void> _stopPaying(Person member) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(groupsApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.stopPayingQuestion(personName(l10n, member)),
      body: l10n.stopPayingNote,
      confirmLabel: l10n.stopPaying,
    );
    if (confirmed && mounted) {
      await _change(() async {
        await api.updatePerson(_group.id, member.id, {
          'bearer_person_id': member.id,
        });
        _reloadEvents();
      });
    }
  }

  Future<void> _leave() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await confirmDialog(
      context,
      title: l10n.leaveGroupQuestion(_group.name),
      body: l10n.leaveGroupNote,
      confirmLabel: l10n.leaveGroup,
    );
    if (!confirmed || !mounted || _busy) return;
    setState(() => _busy = true);
    try {
      await _controller.leave(_group.id);
      if (mounted) context.go(AppRoutes.events);
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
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
    final error = _loadError;
    final custodian = people
        ?.where((p) => p.id == _group.custodianPersonId)
        .firstOrNull;
    return Scaffold(
      appBar: AppBar(
        title: Text(_group.name),
        actions: [
          if (_group.isAdmin)
            IconButton(
              tooltip: l10n.renameGroup,
              icon: const Icon(AppIcons.edit),
              onPressed: _busy ? null : _rename,
            ),
        ],
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: () {
            ref.invalidate(groupGiftProvider(_group.id));
            return _load();
          },
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.all(tokens.pageMargin),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  l10n.groupCounts(_group.memberCount, _group.peopleCount),
                  style: AppTypography.bodyMd.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
                SizedBox(height: tokens.spaceMd),
                if (error != null) ...[
                  Text(
                    authErrorText(l10n, error),
                    textAlign: TextAlign.center,
                    style: AppTypography.bodyMd.copyWith(color: scheme.error),
                  ),
                  TextButton(onPressed: _load, child: Text(l10n.retryButton)),
                ],
                if (people == null && error == null)
                  const Center(child: CircularProgressIndicator()),
                if (people != null) ...[
                  if (_incoming.isNotEmpty) ...[
                    Text(
                      l10n.incomingRequestsTitle(_incoming.length),
                      style: AppTypography.labelLg,
                    ),
                    SizedBox(height: tokens.spaceSm),
                  ],
                  for (final request in _incoming)
                    IncomingRequestCard(
                      request: request,
                      people: people,
                      onAccept: _busy
                          ? null
                          : () => _answer(request, accept: true),
                      onDecline: _busy
                          ? null
                          : () => _answer(request, accept: false),
                    ),
                  PayingForCard(
                    people: people,
                    myPersonId: _group.myPersonId,
                    onStop: _busy ? null : _stopPaying,
                  ),
                  Card(
                    clipBehavior: Clip.antiAlias,
                    child: ListTile(
                      leading: const Icon(AppIcons.settlement),
                      title: Text(l10n.custodianLabel),
                      subtitle: Text(
                        custodian == null
                            ? l10n.custodianNone
                            : personName(l10n, custodian),
                      ),
                      trailing: _group.isAdmin
                          ? const Icon(AppIcons.chevron)
                          : null,
                      onTap: _group.isAdmin && !_busy
                          ? () => _pickCustodian(people)
                          : null,
                    ),
                  ),
                  SizedBox(height: tokens.spaceMd),
                  GroupGiftCard(groupId: _group.id),
                  Card(
                    clipBehavior: Clip.antiAlias,
                    child: ListTile(
                      key: const Key('group-games'),
                      leading: const Icon(AppIcons.entertainment),
                      title: Text(l10n.gamesTitle),
                      subtitle: Text(l10n.gamesEntryHint),
                      trailing: const Icon(AppIcons.chevron),
                      onTap: () => context.push(AppRoutes.groupGames),
                    ),
                  ),
                  SizedBox(height: tokens.spaceMd),
                  Wrap(
                    spacing: tokens.spaceSm,
                    runSpacing: tokens.spaceSm,
                    children: [
                      OutlinedButton.icon(
                        onPressed: _busy ? null : _addDependent,
                        icon: const Icon(AppIcons.personAdd),
                        label: Text(l10n.addDependent),
                      ),
                      if (_group.isAdmin)
                        FilledButton.icon(
                          onPressed: () =>
                              context.push(AppRoutes.groupInvites),
                          icon: const Icon(AppIcons.mail),
                          label: Text(l10n.inviteButton),
                        ),
                    ],
                  ),
                  SizedBox(height: tokens.spaceMd),
                  for (final household in groupHouseholds(people))
                    Card(
                      margin: EdgeInsets.only(bottom: tokens.spaceMd),
                      key: Key('household-${household.bearer.id}'),
                      clipBehavior: Clip.antiAlias,
                      child: Column(
                        children: [
                          for (final person in household.everyone)
                            _PersonRow(
                              person: person,
                              waiting: switch (person.bearerRequest) {
                                final r? => waitingText(l10n, r, people),
                                null => null,
                              },
                              header: person.id == household.bearer.id,
                              permissions: permissionsFor(
                                person,
                                myPersonId: _group.myPersonId,
                                isAdmin: _group.isAdmin,
                              ),
                              enabled: !_busy,
                              onEdit: _edit,
                              onRemove: _remove,
                              onCancelRequest: _cancelRequest,
                            ),
                        ],
                      ),
                    ),
                ],
                SizedBox(height: tokens.spaceLg),
                TextButton.icon(
                  style: TextButton.styleFrom(foregroundColor: scheme.error),
                  onPressed: _busy ? null : _leave,
                  icon: const Icon(AppIcons.logout),
                  label: Text(l10n.leaveGroup),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

enum _PersonAction { edit, cancelRequest, remove }

class _PersonRow extends StatelessWidget {
  const _PersonRow({
    required this.person,
    required this.waiting,
    required this.header,
    required this.permissions,
    required this.enabled,
    required this.onEdit,
    required this.onRemove,
    required this.onCancelRequest,
  });

  final Person person;

  /// Who is being waited for, when the caller has a request open for [person].
  final String? waiting;
  final void Function(PersonBearerRequest) onCancelRequest;

  /// The bearer, at the top of the household.
  final bool header;
  final PersonPermissions permissions;
  final bool enabled;
  final void Function(Person, PersonPermissions) onEdit;
  final void Function(Person) onRemove;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final name = personName(l10n, person);
    final weight = person.weightPermille;
    return ListTile(
      key: Key('person-${person.id}'),
      tileColor: header ? scheme.surfaceContainer : null,
      contentPadding: EdgeInsetsDirectional.only(
        start: header ? tokens.spaceLg : tokens.spaceXl + tokens.spaceLg,
        end: tokens.spaceSm,
      ),
      leading: PersonAvatar(person: person),
      title: Text(
        name,
        style: header ? AppTypography.titleMd : AppTypography.bodyMd,
      ),
      subtitle: Wrap(
        spacing: tokens.spaceSm,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            '${l10n.weightSummary(weightText(l10n, weight))} • '
            '${weightPresetLabel(l10n, weight)}',
            style: AppTypography.bodySm,
          ),
          if (person.role == GroupRole.admin) Pill(label: l10n.roleAdmin),
          if (person.isMe) Pill(label: l10n.youBadge),
          if (!person.isMember) Pill(label: l10n.dependentBadge),
          if (waiting != null) Text(waiting!, style: AppTypography.bodySm),
        ],
      ),
      trailing:
          permissions.canEdit || permissions.remove || waiting != null
          ? PopupMenuButton<_PersonAction>(
              enabled: enabled,
              tooltip: l10n.personMenu(name),
              icon: const Icon(AppIcons.more),
              onSelected: (action) => switch (action) {
                _PersonAction.edit => onEdit(person, permissions),
                _PersonAction.cancelRequest => onCancelRequest(
                  person.bearerRequest!,
                ),
                _PersonAction.remove => onRemove(person),
              },
              itemBuilder: (context) => [
                if (permissions.canEdit)
                  PopupMenuItem(
                    value: _PersonAction.edit,
                    child: Text(l10n.editPerson),
                  ),
                if (waiting != null)
                  PopupMenuItem(
                    value: _PersonAction.cancelRequest,
                    child: Text(l10n.cancelBearerRequest),
                  ),
                if (permissions.remove)
                  PopupMenuItem(
                    value: _PersonAction.remove,
                    child: Text(l10n.removePerson),
                  ),
              ],
            )
          : null,
    );
  }
}

class _RenameDialog extends ConsumerStatefulWidget {
  const _RenameDialog({required this.group});

  final Group group;

  @override
  ConsumerState<_RenameDialog> createState() => _RenameDialogState();
}

class _RenameDialogState extends ConsumerState<_RenameDialog>
    with AuthFormState<_RenameDialog> {
  late final _name = TextEditingController(text: widget.group.name);

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final api = ref.read(groupsApiProvider);
    final ok = await submit(() async {
      final name = _name.text.trim();
      if (name == widget.group.name) return;
      await api.updateGroup(widget.group.id, {'name': name});
    });
    if (ok && mounted) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return AlertDialog(
      title: Text(l10n.renameGroup),
      scrollable: true,
      content: Form(
        key: formKey,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            AuthTextField(
              label: l10n.groupNameLabel,
              controller: _name,
              onSubmitted: _save,
              validator: (v) => groupNameValidator(l10n, v),
            ),
            if (error != null) ...[
              SizedBox(height: tokens.spaceMd),
              AuthErrorBanner(error: error!),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(l10n.cancelButton),
        ),
        FilledButton(
          onPressed: busy ? null : _save,
          child: Text(l10n.saveButton),
        ),
      ],
    );
  }
}
