import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import 'profile_widgets.dart';

/// Change the password, and see or replace the recovery email.
class SecurityScreen extends ConsumerStatefulWidget {
  const SecurityScreen({super.key});

  @override
  ConsumerState<SecurityScreen> createState() => _SecurityScreenState();
}

class _SecurityScreenState extends ConsumerState<SecurityScreen>
    with AuthFormState<SecurityScreen> {
  final _current = TextEditingController();
  final _new = TextEditingController();
  final _confirm = TextEditingController();

  @override
  void dispose() {
    _current.dispose();
    _new.dispose();
    _confirm.dispose();
    super.dispose();
  }

  Future<void> _changePassword() async {
    final ok = await submit(
      () => ref
          .read(authApiProvider)
          .changePassword(
            currentPassword: _current.text,
            newPassword: _new.text,
          ),
      // Lets Android offer to update the saved password.
      saveCredentials: () => true,
    );
    if (ok && mounted) {
      _current.clear();
      _new.clear();
      _confirm.clear();
      showMessage(context, AppLocalizations.of(context).passwordChanged);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final user = ref.watch(authControllerProvider).user;
    final title = AppTypography.titleMd.copyWith(color: scheme.onSurface);
    final note = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    Widget address(String label, String value) => Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: note),
        Text(
          value,
          textDirection: TextDirection.ltr,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurface),
        ),
      ],
    );
    return AuthPage(
      appBar: AppBar(title: Text(l10n.securityTitle)),
      children: [
        AutofillGroup(
          // Offer to save only after a successful change.
          onDisposeAction: AutofillContextAction.cancel,
          child: Form(
            key: formKey,
            child: AuthCard(
              children: [
                Text(l10n.changePasswordTitle, style: title),
                AuthPasswordField(
                  label: l10n.currentPasswordLabel,
                  controller: _current,
                  autofillHints: const [AutofillHints.password],
                  textInputAction: TextInputAction.next,
                  // Not trimmed: spaces are part of a password.
                  validator: (v) =>
                      (v == null || v.isEmpty) ? l10n.fieldRequired : null,
                ),
                AuthPasswordField(
                  label: l10n.newPasswordLabel,
                  controller: _new,
                  autofillHints: const [AutofillHints.newPassword],
                  textInputAction: TextInputAction.next,
                  validator: (v) => newPasswordValidator(l10n, v),
                ),
                AuthPasswordField(
                  label: l10n.confirmPasswordLabel,
                  controller: _confirm,
                  autofillHints: const [AutofillHints.newPassword],
                  textInputAction: TextInputAction.done,
                  onSubmitted: _changePassword,
                  validator: (v) => confirmValidator(l10n, v, _new.text),
                ),
                Text(l10n.changePasswordNote, style: note),
                if (error != null) AuthErrorBanner(error: error!),
                AuthSubmitButton(
                  label: l10n.changePasswordButton,
                  busy: busy,
                  onPressed: _changePassword,
                ),
              ],
            ),
          ),
        ),
        SizedBox(height: tokens.spaceLg),
        AuthCard(
          children: [
            Text(l10n.emailSectionTitle, style: title),
            if (user?.email != null)
              address(l10n.verifiedEmailLabel, user!.email!),
            if (user?.pendingEmail != null)
              address(l10n.pendingEmailLabel, user!.pendingEmail!),
            if (user?.email == null)
              Text(
                l10n.uxAuthNoRecoveryWithoutEmail,
                style: AppTypography.bodySm.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
            OutlinedButton(
              onPressed: () => context.push(AppRoutes.profileEmail),
              child: Text(
                user?.email == null ? l10n.uxAuthAddEmail : l10n.changeEmail,
              ),
            ),
          ],
        ),
      ],
    );
  }
}
