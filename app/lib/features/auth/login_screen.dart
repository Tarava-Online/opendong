import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_skin.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../../theme/brand_logo.dart';
import '../../theme/skin_widgets.dart';
import '../groups/first_steps.dart';
import 'auth_widgets.dart';

/// Sign-in and sign-up on one page (ADR-0018). The server answers a wrong
/// password and an unknown number the same way, so the page never guesses: on
/// "invalid credentials" it offers to create the account with the same number.
class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen>
    with AuthFormState<LoginScreen> {
  final _phone = TextEditingController();
  final _password = TextEditingController();
  final _name = TextEditingController();
  final _confirm = TextEditingController();
  bool _saveCredentials = true;

  /// The card is open for creating an account (name and confirmation).
  bool _creating = false;

  /// The last sign-up was refused because the number already has an account.
  bool _taken = false;

  @override
  void dispose() {
    _phone.dispose();
    _password.dispose();
    _name.dispose();
    _confirm.dispose();
    super.dispose();
  }

  AuthController get _auth => ref.read(authControllerProvider.notifier);

  void _continue() => _creating ? _signup() : _login();

  Future<void> _login() async {
    setState(() => _taken = false);
    await submit(
      () => _auth.login(phone: _phone.text.trim(), password: _password.text),
      saveCredentials: () => _saveCredentials,
    );
  }

  Future<void> _signup() async {
    setState(() => _taken = false);
    // The router removes this page as soon as the account exists, so what the
    // first steps need is taken from the context now.
    final container = ProviderScope.containerOf(context, listen: false);
    final router = GoRouter.maybeOf(context);
    final messenger = ScaffoldMessenger.of(context);
    final l10n = AppLocalizations.of(context);
    final ok = await submit(
      () => _auth.signup(
        phone: _phone.text.trim(),
        displayName: _name.text.trim(),
        password: _password.text,
      ),
      saveCredentials: () => _saveCredentials,
    );
    if (ok) {
      await runFirstSteps(
        container: container,
        router: router,
        messenger: messenger,
        l10n: l10n,
      );
    } else if (mounted && error?.code == ApiErrorCode.phoneUnavailable) {
      // Somebody has this number: back to signing in, with a way to recover.
      setState(() {
        _creating = false;
        _taken = true;
        error = null;
        _name.clear();
        _confirm.clear();
      });
    }
  }

  void _openCreate() => setState(() {
    _creating = true;
    error = null;
  });

  void _closeCreate() => setState(() {
    _creating = false;
    error = null;
    _name.clear();
    _confirm.clear();
  });

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final wrongCredentials =
        !_creating && error?.code == ApiErrorCode.invalidCredentials;
    final note = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    return AuthPage(
      children: [
        if (AppSkinTheme.isDecorated(context)) ...[
          const SkinBanner(),
          SizedBox(height: tokens.spaceLg),
        ],
        const Center(child: BrandLogo(size: 128)),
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
                // The page serves both; "Continue" below is the one button.
                Text(
                  _creating ? l10n.signupTitle : l10n.loginButton,
                  style: AppTypography.titleMd,
                ),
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
                if (_creating)
                  AuthTextField(
                    label: l10n.displayNameLabel,
                    controller: _name,
                    textInputAction: TextInputAction.next,
                    validator: (v) => requiredValidator(l10n, v),
                  ),
                AuthPasswordField(
                  label: _creating ? l10n.newPasswordLabel : l10n.passwordLabel,
                  controller: _password,
                  autofillHints: [
                    _creating
                        ? AutofillHints.newPassword
                        : AutofillHints.password,
                  ],
                  textInputAction: _creating
                      ? TextInputAction.next
                      : TextInputAction.done,
                  onSubmitted: _creating ? null : _continue,
                  validator: (v) => _creating
                      ? newPasswordValidator(l10n, v)
                      : (v == null || v.isEmpty)
                      ? l10n.fieldRequired
                      : null,
                ),
                if (_creating)
                  AuthPasswordField(
                    label: l10n.confirmPasswordLabel,
                    controller: _confirm,
                    autofillHints: const [AutofillHints.newPassword],
                    textInputAction: TextInputAction.done,
                    onSubmitted: _continue,
                    validator: (v) =>
                        confirmValidator(l10n, v, _password.text),
                  ),
                if (_creating) Text(l10n.uxAuthCreateNote, style: note),
                if (_creating) Text(l10n.signupPhoneNote, style: note),
                AuthCheckboxRow(
                  value: _saveCredentials,
                  onChanged: (v) => setState(() => _saveCredentials = v),
                  label: l10n.saveCredentialsOnDevice,
                ),
                if (wrongCredentials)
                  AuthErrorBanner(
                    error: error!,
                    message: l10n.uxAuthWrongCredentials,
                  )
                else if (error != null)
                  AuthErrorBanner(error: error!),
                if (_taken)
                  Semantics(
                    liveRegion: true,
                    child: Text(
                      l10n.uxAuthNumberTaken,
                      style: AppTypography.bodyMd.copyWith(color: scheme.error),
                    ),
                  ),
                AuthSubmitButton(
                  label: _creating ? l10n.signupButton : l10n.uxAuthContinue,
                  busy: busy,
                  onPressed: _continue,
                ),
                if (wrongCredentials)
                  OutlinedButton(
                    onPressed: busy ? null : _openCreate,
                    child: Text(l10n.uxAuthCreateWithNumber),
                  ),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    TextButton(
                      onPressed: () => context.push(AppRoutes.recover),
                      child: Text(l10n.forgotPassword),
                    ),
                    if (_creating)
                      TextButton(
                        onPressed: busy ? null : _closeCreate,
                        child: Text(l10n.uxAuthBackToLogin),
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
