import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'auth_widgets.dart';

class SignupScreen extends ConsumerStatefulWidget {
  const SignupScreen({super.key});

  @override
  ConsumerState<SignupScreen> createState() => _SignupScreenState();
}

class _SignupScreenState extends ConsumerState<SignupScreen>
    with AuthFormState<SignupScreen> {
  final _phone = TextEditingController();
  final _name = TextEditingController();
  final _password = TextEditingController();
  final _confirm = TextEditingController();

  @override
  void dispose() {
    _phone.dispose();
    _name.dispose();
    _password.dispose();
    _confirm.dispose();
    super.dispose();
  }

  void _signup() => submit(
    () => ref
        .read(authControllerProvider.notifier)
        .signup(
          phone: _phone.text.trim(),
          displayName: _name.text.trim(),
          password: _password.text,
        ),
    saveCredentials: () => true,
  );

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return AuthPage(
      appBar: AppBar(title: Text(l10n.signupTitle)),
      children: [
        AutofillGroup(
          child: Form(
            key: formKey,
            child: AuthCard(
              children: [
                AuthTextField(
                  label: l10n.phoneLabel,
                  controller: _phone,
                  ltr: true,
                  keyboardType: TextInputType.phone,
                  textInputAction: TextInputAction.next,
                  autofillHints: const [
                    AutofillHints.telephoneNumber,
                    AutofillHints.username,
                  ],
                  validator: (v) => requiredValidator(l10n, v),
                ),
                Text(
                  l10n.signupPhoneNote,
                  style: AppTypography.bodySm.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
                AuthTextField(
                  label: l10n.displayNameLabel,
                  controller: _name,
                  textInputAction: TextInputAction.next,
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
                  onSubmitted: _signup,
                  validator: (v) => confirmValidator(l10n, v, _password.text),
                ),
                if (error != null) AuthErrorBanner(error: error!),
                AuthSubmitButton(
                  label: l10n.signupButton,
                  busy: busy,
                  onPressed: _signup,
                ),
              ],
            ),
          ),
        ),
        SizedBox(height: tokens.spaceLg),
      ],
    );
  }
}
