import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/group_models.dart';
import '../../core/invite_code.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import 'group_widgets.dart';
import 'open_group.dart';

/// Join with an invite code: look at the group first, then join.
class JoinGroupScreen extends ConsumerStatefulWidget {
  const JoinGroupScreen({super.key});

  @override
  ConsumerState<JoinGroupScreen> createState() => _JoinGroupScreenState();
}

class _JoinGroupScreenState extends ConsumerState<JoinGroupScreen>
    with AuthFormState<JoinGroupScreen> {
  final _code = TextEditingController();

  /// The group behind [_previewCode].
  InvitePreview? _preview;
  String? _previewCode;

  @override
  void initState() {
    super.initState();
    _code.addListener(_dropStalePreview);
  }

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  void _dropStalePreview() {
    if (_preview == null) return;
    if (normalizeInviteCode(_code.text) != _previewCode) {
      setState(() => _preview = null);
    }
  }

  Future<void> _check() async {
    final api = ref.read(groupsApiProvider);
    await submit(() async {
      final code = normalizeInviteCode(_code.text)!;
      setState(() => _preview = null);
      final preview = await api.previewInvite(code);
      // The field changed while asking: the answer is for another code.
      if (mounted && normalizeInviteCode(_code.text) == code) {
        setState(() {
          _preview = preview;
          _previewCode = code;
        });
      }
    });
  }

  Future<void> _join() async {
    final code = _previewCode;
    if (code == null) return;
    final openGroup = groupPageOpener(context);
    String? joined;
    // Not gated on `mounted`: the redirect may have removed this screen.
    await submit(() async {
      joined = await ref
          .read(groupsControllerProvider.notifier)
          .joinWithCode(code);
    });
    openGroup(joined);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final preview = _preview;
    final note = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    return AuthPage(
      appBar: AppBar(title: Text(l10n.joinTitle)),
      children: [
        Form(
          key: formKey,
          child: AuthCard(
            children: [
              AuthTextField(
                label: l10n.inviteCodeLabel,
                controller: _code,
                ltr: true,
                monospace: true,
                keyboardType: TextInputType.visiblePassword,
                textInputAction: TextInputAction.done,
                onSubmitted: _check,
                validator: (v) => normalizeInviteCode(v ?? '') == null
                    ? l10n.inviteCodeInvalid
                    : null,
              ),
              if (error != null) AuthErrorBanner(error: error!),
              if (preview == null)
                AuthSubmitButton(
                  label: l10n.checkCode,
                  busy: busy,
                  onPressed: _check,
                ),
            ],
          ),
        ),
        if (preview != null) ...[
          SizedBox(height: tokens.spaceLg),
          AuthCard(
            children: [
              Text(preview.groupName, style: AppTypography.headlineMd),
              Text(l10n.previewMembers(preview.memberCount)),
              Text(
                l10n.expiresOn(formatDay(l10n, preview.expiresAt)),
                style: note,
              ),
              if (preview.alreadyMember) Text(l10n.alreadyMember),
              AuthSubmitButton(
                label: preview.alreadyMember
                    ? l10n.openGroup
                    : l10n.joinButton,
                busy: busy,
                onPressed: _join,
              ),
            ],
          ),
        ],
      ],
    );
  }
}
