import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'auth_widgets.dart';

/// Step 2 of a password reset: the emailed code and the new password. Success
/// signs the user in; the router then leaves this screen.
class RecoverConfirmScreen extends ConsumerStatefulWidget {
  const RecoverConfirmScreen({required this.phone, super.key});

  final String phone;

  @override
  ConsumerState<RecoverConfirmScreen> createState() =>
      _RecoverConfirmScreenState();
}

class _RecoverConfirmScreenState extends ConsumerState<RecoverConfirmScreen>
    with AuthFormState<RecoverConfirmScreen> {
  final _code = TextEditingController();
  final _password = TextEditingController();
  final _confirm = TextEditingController();

  @override
  void dispose() {
    _code.dispose();
    _password.dispose();
    _confirm.dispose();
    super.dispose();
  }

  void _recover() => submit(
    () => ref
        .read(authControllerProvider.notifier)
        .recover(
          phone: widget.phone,
          // Sent as typed: the server accepts Persian and Arabic-Indic digits.
          code: _code.text.trim(),
          newPassword: _password.text,
        ),
    // Lets Android offer to update the saved password.
    saveCredentials: () => true,
  );

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return AuthPage(
      appBar: AppBar(title: Text(l10n.recoverTitle)),
      children: [
        // Neutral on purpose: never claims that a mail was sent.
        Text(
          l10n.recoverNeutral,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceLg),
        AutofillGroup(
          child: Form(
            key: formKey,
            child: AuthCard(
              children: [
                AuthTextField(
                  label: l10n.codeLabel,
                  controller: _code,
                  ltr: true,
                  monospace: true,
                  keyboardType: TextInputType.number,
                  textInputAction: TextInputAction.next,
                  autofillHints: const [AutofillHints.oneTimeCode],
                  validator: (v) => requiredValidator(l10n, v),
                ),
                AuthPasswordField(
                  label: l10n.newPasswordLabel,
                  controller: _password,
                  autofillHints: const [AutofillHints.newPassword],
                  textInputAction: TextInputAction.next,
                  validator: (v) => newPasswordValidator(l10n, v),
                ),
                AuthPasswordField(
                  label: l10n.confirmPasswordLabel,
                  controller: _confirm,
                  autofillHints: const [AutofillHints.newPassword],
                  textInputAction: TextInputAction.done,
                  onSubmitted: _recover,
                  validator: (v) => confirmValidator(l10n, v, _password.text),
                ),
                if (error != null) AuthErrorBanner(error: error!),
                AuthSubmitButton(
                  label: l10n.recoverButton,
                  busy: busy,
                  onPressed: _recover,
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}
