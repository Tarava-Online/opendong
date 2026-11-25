import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../core/invite_code.dart';
import '../../core/payment.dart';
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
    try {
      final invites = await api.invites(_group.id);
      if (mounted && fetch == _fetch) {
        setState(() {
          _invites = invites;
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
    setState(() => _busy = true);
    try {
      await api.revokeInvite(_group.id, invite.id);
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    }
    if (!mounted) return;
    await _load();
    if (mounted) setState(() => _busy = false);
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
                    child: ListTile(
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
                  ),
              ],
            ),
          ),
        ),
      ),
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

  /// Held only while the screen is open: the server never shows it again.
  String? _code;

  @override
  void dispose() {
    _maxUses.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    final api = ref.read(groupsApiProvider);
    final ok = await submit(() async {
      final text = _maxUses.text.trim();
      final created = await api.createInvite(
        widget.group.id,
        maxUses: text.isEmpty ? null : _parseMaxUses(text),
      );
      if (mounted) setState(() => _code = formatInviteCode(created.code));
    });
    if (ok && mounted) widget.onCreated();
  }

  Future<void> _copy(String code) async {
    final l10n = AppLocalizations.of(context);
    await ref.read(copyTextProvider)(code);
    if (mounted) showMessage(context, l10n.codeCopied);
  }

  Future<void> _share(String code) async {
    final l10n = AppLocalizations.of(context);
    // Isolated left to right, so the code keeps its order inside Persian text.
    final isolated = String.fromCharCodes([0x2066, ...code.codeUnits, 0x2069]);
    final text = l10n.inviteShareText(widget.group.name, isolated);
    try {
      await ref.read(shareTextProvider)(text);
    } on Exception {
      if (mounted) showMessage(context, l10n.shareFailed);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final code = _code;
    return Form(
      key: formKey,
      child: AuthCard(
        children: [
          Text(l10n.inviteCodeSection, style: AppTypography.titleMd),
          if (code != null) ...[
            FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                code,
                key: const Key('invite-code'),
                textDirection: TextDirection.ltr,
                style: AppTypography.displayLg.copyWith(
                  color: scheme.primary,
                  fontFamily: 'monospace',
                ),
              ),
            ),
            Text(l10n.codeShownOnce, textAlign: TextAlign.center),
            Wrap(
              alignment: WrapAlignment.center,
              spacing: tokens.spaceSm,
              children: [
                OutlinedButton.icon(
                  onPressed: () => _copy(code),
                  icon: const Icon(AppIcons.copy),
                  label: Text(l10n.copyCode),
                ),
                FilledButton.icon(
                  onPressed: () => _share(code),
                  icon: const Icon(AppIcons.share),
                  label: Text(l10n.shareCode),
                ),
              ],
            ),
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
  bool _sent = false;

  @override
  void dispose() {
    _phone.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final api = ref.read(groupsApiProvider);
    final ok = await submit(() async {
      setState(() => _sent = false);
      await api.createPhoneInvite(
        widget.groupId,
        phone: toAsciiDigits(_phone.text.trim()),
      );
    });
    if (ok && mounted) {
      _phone.clear();
      setState(() => _sent = true);
      widget.onSent();
    }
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
            label: l10n.phoneLabel,
            controller: _phone,
            ltr: true,
            keyboardType: TextInputType.phone,
            textInputAction: TextInputAction.done,
            onSubmitted: _send,
            validator: (v) => requiredValidator(l10n, v),
          ),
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
