import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'auth_widgets.dart';

class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen>
    with AuthFormState<LoginScreen> {
  final _phone = TextEditingController();
  final _password = TextEditingController();
  bool _saveCredentials = true;

  @override
  void dispose() {
    _phone.dispose();
    _password.dispose();
    super.dispose();
  }

  void _login() => submit(
    () => ref
        .read(authControllerProvider.notifier)
        .login(phone: _phone.text.trim(), password: _password.text),
    saveCredentials: () => _saveCredentials,
  );

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return AuthPage(
      children: [
        const Center(child: _BrandLogo()),
        SizedBox(height: tokens.spaceLg),
        Text(
          l10n.appName,
          textAlign: TextAlign.center,
          style: AppTypography.displayLgMobile.copyWith(color: scheme.primary),
        ),
        SizedBox(height: tokens.spaceSm),
        Text(
          l10n.authTagline,
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceXl),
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
                AuthPasswordField(
                  label: l10n.passwordLabel,
                  controller: _password,
                  autofillHints: const [AutofillHints.password],
                  textInputAction: TextInputAction.done,
                  onSubmitted: _login,
                  validator: (v) => (v == null || v.isEmpty)
                      ? l10n.fieldRequired
                      : null,
                ),
                AuthCheckboxRow(
                  value: _saveCredentials,
                  onChanged: (v) => setState(() => _saveCredentials = v),
                  label: l10n.saveCredentialsOnDevice,
                ),
                if (error != null) AuthErrorBanner(error: error!),
                AuthSubmitButton(
                  label: l10n.loginButton,
                  busy: busy,
                  onPressed: _login,
                ),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    TextButton(
                      onPressed: () => context.push(AppRoutes.recover),
                      child: Text(l10n.forgotPassword),
                    ),
                    TextButton(
                      style: TextButton.styleFrom(
                        foregroundColor: scheme.secondary,
                      ),
                      onPressed: () => context.push(AppRoutes.signup),
                      child: Text(l10n.createAccount),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        SizedBox(height: tokens.spaceLg),
        Text(
          l10n.authFooterNote,
          textAlign: TextAlign.center,
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
      ],
    );
  }
}

/// 80x80, radius 20, outline-variant border. Placeholder with the brand icon
/// until a logo asset exists.
class _BrandLogo extends StatelessWidget {
  const _BrandLogo();

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      width: 80,
      height: 80,
      decoration: BoxDecoration(
        color: scheme.primaryContainer,
        borderRadius: BorderRadius.circular(tokens.radiusXl),
        border: Border.all(color: scheme.outlineVariant),
      ),
      child: Icon(
        AppIcons.settlement,
        size: 40,
        color: scheme.onPrimaryContainer,
      ),
    );
  }
}
