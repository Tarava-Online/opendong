import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import 'platform_services.dart';
import 'profile_widgets.dart';

/// Danger zone: warning, password and a typed word. A non-zero balance needs a
/// second confirmation. On success the router goes to the login screen.
class DeleteAccountScreen extends ConsumerStatefulWidget {
  const DeleteAccountScreen({super.key});

  @override
  ConsumerState<DeleteAccountScreen> createState() =>
      _DeleteAccountScreenState();
}

class _DeleteAccountScreenState extends ConsumerState<DeleteAccountScreen>
    with AuthFormState<DeleteAccountScreen> {
  final _password = TextEditingController();
  final _word = TextEditingController();

  @override
  void dispose() {
    _password.dispose();
    _word.dispose();
    super.dispose();
  }

  Future<void> _delete({bool confirmBalance = false}) async {
    final auth = ref.read(authControllerProvider.notifier);
    final ok = await submit(
      () => auth.deleteAccount(
        password: _password.text,
        confirmBalance: confirmBalance,
      ),
    );
    if (ok || !mounted || confirmBalance) return;
    if (error?.code != ApiErrorCode.balanceNotZero) return;
    final l10n = AppLocalizations.of(context);
    final confirmed = await confirmDialog(
      context,
      title: l10n.balanceDialogTitle,
      body: l10n.errorBalanceNotZero,
      confirmLabel: l10n.deleteAnyway,
    );
    if (confirmed && mounted) await _delete(confirmBalance: true);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final word = l10n.deleteConfirmWord;
    return SecureScreen(
      child: AuthPage(
        appBar: AppBar(title: Text(l10n.deleteAccount)),
        children: [
          DecoratedBox(
            decoration: BoxDecoration(
              color: scheme.errorContainer,
              borderRadius: BorderRadius.circular(tokens.radiusXl),
            ),
            child: Padding(
              padding: EdgeInsets.all(tokens.spaceLg),
              child: Column(
                children: [
                  Icon(AppIcons.warning, color: scheme.onErrorContainer),
                  SizedBox(height: tokens.spaceSm),
                  Text(
                    l10n.deleteWarning,
                    style: AppTypography.bodyMd.copyWith(
                      color: scheme.onErrorContainer,
                    ),
                  ),
                ],
              ),
            ),
          ),
          SizedBox(height: tokens.spaceLg),
          AutofillGroup(
            // Not a login form: never offer to save what was typed here.
            onDisposeAction: AutofillContextAction.cancel,
            child: Form(
              key: formKey,
              child: AuthCard(
                children: [
                  AuthPasswordField(
                    label: l10n.passwordLabel,
                    controller: _password,
                    autofillHints: const [AutofillHints.password],
                    textInputAction: TextInputAction.next,
                    validator: (v) =>
                        (v == null || v.isEmpty) ? l10n.fieldRequired : null,
                  ),
                  AuthTextField(
                    label: l10n.deleteTypeToConfirm(word),
                    controller: _word,
                    textInputAction: TextInputAction.done,
                    validator: (v) =>
                        (v ?? '').trim().toUpperCase() == word.toUpperCase()
                        ? null
                        : l10n.deleteConfirmMismatch,
                  ),
                  if (error != null) AuthErrorBanner(error: error!),
                  FilledButton(
                    style: FilledButton.styleFrom(
                      backgroundColor: scheme.error,
                      foregroundColor: scheme.onError,
                    ),
                    onPressed: busy ? null : _delete,
                    child: busy
                        ? const SizedBox.square(
                            dimension: 20,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : Text(l10n.deleteButton),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
