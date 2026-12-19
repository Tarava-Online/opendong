import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../auth/auth_providers.dart';
import '../../core/invite_code.dart';
import '../../core/payment.dart';
import '../../core/phone_list.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../auth/auth_widgets.dart';
import '../profile/profile_widgets.dart';
import 'group_services.dart';
import 'group_widgets.dart';

const int _defaultMaxUses = 10;
const int _maxMaxUses = 50;

/// 1..50 (Persian digits accepted), else null.
int? _parseMaxUses(String input) {
  final value = int.tryParse(toAsciiDigits(input.trim()));
  return value != null && value >= 1 && value <= _maxMaxUses ? value : null;
}

/// Admins: create a code, invite a number, see and revoke active invites.
class InvitesScreen extends ConsumerStatefulWidget {
  const InvitesScreen({super.key});

  @override
  ConsumerState<InvitesScreen> createState() => _InvitesScreenState();
}

class _InvitesScreenState extends ConsumerState<InvitesScreen> {
  late final Group _group;
  List<Invite>? _invites;

  /// The codes this phone kept for the group's invites, by invite id.
  Map<String, String> _codes = const {};
  ApiException? _loadError;
  bool _busy = false;

  /// Only the newest fetch may show its answer.
  int _fetch = 0;

  @override
  void initState() {
    super.initState();
    _group = ref.read(currentGroupProvider)!;
    _load();
  }

  Future<void> _load() async {
    final fetch = ++_fetch;
    final api = ref.read(groupsApiProvider);
    final session = ref.read(sessionStoreProvider);
    // Read before asking: only these codes may be pruned by the answer.
    final storedBefore = (await session.readInviteCodes(_group.id)).keys.toSet();
    if (!mounted) return;
    try {
      final invites = await api.invites(_group.id);
      await session.pruneInviteCodes(
        _group.id,
        storedBefore: storedBefore,
        activeIds: {for (final invite in invites) invite.id},
      );
      final codes = await session.readInviteCodes(_group.id);
      if (mounted && fetch == _fetch) {
        setState(() {
          _invites = invites;
          _codes = codes;
          _loadError = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted && fetch == _fetch) setState(() => _loadError = e);
    }
  }

  Future<void> _revoke(Invite invite) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(groupsApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.revokeInviteQuestion,
      confirmLabel: l10n.revokeInvite,
    );
    if (!confirmed || !mounted) return;
    final session = ref.read(sessionStoreProvider);
    setState(() => _busy = true);
    try {
      await api.revokeInvite(_group.id, invite.id);
      await session.removeInviteCode(invite.id);
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    }
    if (!mounted) return;
    await _load();
    if (mounted) setState(() => _busy = false);
  }

  /// The code of an active invite, or why this phone cannot show it.
  Widget _listedCode(BuildContext context, Invite invite) {
    final scheme = Theme.of(context).colorScheme;
    final stored = _codes[invite.id];
    if (stored == null) {
      return Text(
        AppLocalizations.of(context).codeOnlyOnCreator,
        style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
      );
    }
    final code = formatInviteCode(stored);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _CodeText(
          code,
          key: Key('stored-code-${invite.id}'),
          style: AppTypography.headlineMd,
        ),
        _CodeActions(groupName: _group.name, code: code),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final invites = _invites;
    final error = _loadError;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.inviteTitle)),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: _load,
          // Not a lazy list: a shown code must survive scrolling.
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.all(tokens.pageMargin),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _CodeInviteCard(group: _group, onCreated: _load),
                SizedBox(height: tokens.spaceLg),
                _PhoneInviteCard(groupId: _group.id, onSent: _load),
                SizedBox(height: tokens.spaceLg),
                Text(l10n.activeInvites, style: AppTypography.titleMd),
                SizedBox(height: tokens.spaceSm),
                if (error != null) ...[
                  Text(
                    authErrorText(l10n, error),
                    textAlign: TextAlign.center,
                    style: AppTypography.bodyMd.copyWith(color: scheme.error),
                  ),
                  TextButton(onPressed: _load, child: Text(l10n.retryButton)),
                ],
                if (invites == null && error == null)
                  const Center(child: CircularProgressIndicator()),
                if (invites != null && invites.isEmpty)
                  Text(l10n.noActiveInvites),
                for (final invite in invites ?? const <Invite>[])
                  Card(
                    key: Key('invite-${invite.id}'),
                    margin: EdgeInsets.only(bottom: tokens.spaceSm),
                    clipBehavior: Clip.antiAlias,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        ListTile(
                          leading: Icon(
                            invite.kind == InviteKind.code
                                ? AppIcons.key
                                : AppIcons.smartphone,
                          ),
                          title: invite.phone == null
                              ? Text(l10n.codeInviteLabel)
                              : Text(
                                  invite.phone!,
                                  textDirection: TextDirection.ltr,
                                  textAlign: TextAlign.right,
                                ),
                          subtitle: Text(
                            '${l10n.inviteUses(invite.uses, invite.maxUses)}\n'
                            '${l10n.expiresOn(formatDay(l10n, invite.expiresAt))}',
                          ),
                          isThreeLine: true,
                          trailing: TextButton(
                            onPressed: _busy ? null : () => _revoke(invite),
                            child: Text(l10n.revokeInvite),
                          ),
                        ),
                        if (invite.kind == InviteKind.code)
                          Padding(
                            padding: EdgeInsets.fromLTRB(
                              tokens.spaceLg,
                              0,
                              tokens.spaceLg,
                              tokens.spaceMd,
                            ),
                            child: _listedCode(context, invite),
                          ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// A formatted invite code: left to right, monospace, shrunk to fit.
class _CodeText extends StatelessWidget {
  const _CodeText(this.code, {required this.style, super.key});

  final String code;
  final TextStyle style;

  @override
  Widget build(BuildContext context) => FittedBox(
    fit: BoxFit.scaleDown,
    child: Text(
      code,
      textDirection: TextDirection.ltr,
      style: style.copyWith(
        color: Theme.of(context).colorScheme.primary,
        fontFamily: 'monospace',
      ),
    ),
  );
}

/// Copy and share for a formatted invite code of the group [groupName].
class _CodeActions extends ConsumerWidget {
  const _CodeActions({required this.groupName, required this.code});

  final String groupName;
  final String code;

  Future<void> _copy(BuildContext context, WidgetRef ref) async {
    final l10n = AppLocalizations.of(context);
    await ref.read(copyTextProvider)(code);
    if (context.mounted) showMessage(context, l10n.codeCopied);
  }

  Future<void> _share(BuildContext context, WidgetRef ref) async {
    final l10n = AppLocalizations.of(context);
    // Isolated left to right, so the code keeps its order inside Persian text.
    final isolated = String.fromCharCodes([0x2066, ...code.codeUnits, 0x2069]);
    final text = l10n.inviteShareText(groupName, isolated);
    try {
      await ref.read(shareTextProvider)(text);
    } on Exception {
      if (context.mounted) showMessage(context, l10n.shareFailed);
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Wrap(
      alignment: WrapAlignment.center,
      spacing: tokens.spaceSm,
      children: [
        OutlinedButton.icon(
          onPressed: () => _copy(context, ref),
          icon: const Icon(AppIcons.copy),
          label: Text(l10n.copyCode),
        ),
        FilledButton.icon(
          onPressed: () => _share(context, ref),
          icon: const Icon(AppIcons.share),
          label: Text(l10n.shareCode),
        ),
      ],
    );
  }
}

class _CodeInviteCard extends ConsumerStatefulWidget {
  const _CodeInviteCard({required this.group, required this.onCreated});

  final Group group;
  final VoidCallback onCreated;

  @override
  ConsumerState<_CodeInviteCard> createState() => _CodeInviteCardState();
}

class _CodeInviteCardState extends ConsumerState<_CodeInviteCard>
    with AuthFormState<_CodeInviteCard> {
  final _maxUses = TextEditingController(text: '$_defaultMaxUses');

  /// The code just created. The server never shows it again; this phone keeps
  /// a copy for the list of active invites.
  String? _code;

  /// Keeping that copy failed: this card is the only place it is shown.
  bool _notKept = false;

  @override
  void dispose() {
    _maxUses.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    final api = ref.read(groupsApiProvider);
    final session = ref.read(sessionStoreProvider);
    final ok = await submit(() async {
      final text = _maxUses.text.trim();
      // A logout while the call runs must not leave the code on the phone.
      final generation = session.generation;
      final created = await api.createInvite(
        widget.group.id,
        maxUses: text.isEmpty ? null : _parseMaxUses(text),
      );
      if (mounted) {
        setState(() {
          _code = formatInviteCode(created.code);
          _notKept = false;
        });
      }
      // Also when the screen is gone, and before the list is loaded again.
      final kept = await session.saveInviteCode(
        inviteId: created.invite.id,
        groupId: widget.group.id,
        code: created.code,
        generation: generation,
      );
      if (mounted && !kept) setState(() => _notKept = true);
    });
    if (ok && mounted) widget.onCreated();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final code = _code;
    return Form(
      key: formKey,
      child: AuthCard(
        children: [
          Text(l10n.inviteCodeSection, style: AppTypography.titleMd),
          if (code != null) ...[
            _CodeText(
              code,
              key: const Key('invite-code'),
              style: AppTypography.displayLg,
            ),
            Text(
              _notKept ? l10n.codeNotKept : l10n.codeKeptHere,
              textAlign: TextAlign.center,
            ),
            _CodeActions(groupName: widget.group.name, code: code),
          ],
          AuthTextField(
            label: l10n.maxUsesLabel,
            controller: _maxUses,
            ltr: true,
            keyboardType: TextInputType.number,
            validator: (v) {
              final text = (v ?? '').trim();
              return text.isEmpty || _parseMaxUses(text) != null
                  ? null
                  : l10n.maxUsesInvalid;
            },
          ),
          if (error != null) AuthErrorBanner(error: error!),
          AuthSubmitButton(
            label: l10n.createCodeButton,
            busy: busy,
            onPressed: _create,
          ),
        ],
      ),
    );
  }
}

class _PhoneInviteCard extends ConsumerStatefulWidget {
  const _PhoneInviteCard({required this.groupId, required this.onSent});

  final String groupId;
  final VoidCallback onSent;

  @override
  ConsumerState<_PhoneInviteCard> createState() => _PhoneInviteCardState();
}

class _PhoneInviteCardState extends ConsumerState<_PhoneInviteCard>
    with AuthFormState<_PhoneInviteCard> {
  final _phone = TextEditingController();

  /// What the last send did, in words: how many went through and how many
  /// entries were not numbers.
  String? _result;

  /// Show the neutral note: the invites are recorded for any number.
  bool _sent = false;

  @override
  void dispose() {
    _phone.dispose();
    super.dispose();
  }

  /// Sends the numbers one by one with the one-number endpoint. The first
  /// error (a rate limit included) stops the run; what was not sent stays in
  /// the field.
  Future<void> _send() async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(groupsApiProvider);
    final list = parsePhoneList(_phone.text);
    if (!(formKey.currentState?.validate() ?? false)) return;
    if (list.valid.isEmpty) {
      setState(() {
        _sent = false;
        _result = l10n.uxAuthInvitesNoneValid;
      });
      return;
    }
    var sent = 0;
    setState(() {
      _sent = false;
      _result = null;
    });
    final ok = await submit(() async {
      for (final phone in list.valid) {
        await api.createPhoneInvite(widget.groupId, phone: phone);
        sent++;
      }
    });
    if (!mounted) return;
    setState(() {
      _sent = sent > 0;
      if (ok) {
        _phone.clear();
        _result = list.invalid == 0
            ? l10n.uxAuthInvitesDone(sent)
            : l10n.uxAuthInvitesDoneBad(sent, list.invalid);
      } else {
        _phone.text = list.valid.skip(sent).join('\n');
        _result = l10n.uxAuthInvitesStopped(sent);
      }
    });
    if (sent > 0) widget.onSent();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Form(
      key: formKey,
      child: AuthCard(
        children: [
          Text(l10n.phoneInviteSection, style: AppTypography.titleMd),
          AuthTextField(
            label: l10n.uxAuthPhonesLabel,
            controller: _phone,
            ltr: true,
            keyboardType: TextInputType.multiline,
            textInputAction: TextInputAction.newline,
            minLines: 2,
            maxLines: 6,
            validator: (v) => requiredValidator(l10n, v),
          ),
          if (_result case final result?)
            Semantics(liveRegion: true, child: Text(result)),
          if (error != null) AuthErrorBanner(error: error!),
          // The same for every number: it never says who has an account.
          if (_sent)
            Semantics(liveRegion: true, child: Text(l10n.phoneInviteNeutral)),
          AuthSubmitButton(
            label: l10n.sendPhoneInvite,
            busy: busy,
            onPressed: _send,
          ),
        ],
      ),
    );
  }
}
