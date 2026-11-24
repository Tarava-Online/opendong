import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'auth_widgets.dart';

/// Step 1 of a password reset: the phone number. The server answers 202 for
/// every number, so the next screen can only say "if there is one, …".
class RecoverRequestScreen extends ConsumerStatefulWidget {
  const RecoverRequestScreen({super.key});

  @override
  ConsumerState<RecoverRequestScreen> createState() =>
      _RecoverRequestScreenState();
}

class _RecoverRequestScreenState extends ConsumerState<RecoverRequestScreen>
    with AuthFormState<RecoverRequestScreen> {
  final _phone = TextEditingController();

  @override
  void dispose() {
    _phone.dispose();
    super.dispose();
  }

  Future<void> _request() async {
    final phone = _phone.text.trim();
    final ok = await submit(
      () => ref.read(authControllerProvider.notifier).recoverRequest(phone: phone),
    );
    if (ok && mounted) unawaited(context.push(AppRoutes.recoverConfirm, extra: phone));
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return AuthPage(
      appBar: AppBar(title: Text(l10n.recoverTitle)),
      children: [
        Text(
          l10n.recoverRequestIntro,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceLg),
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
                  textInputAction: TextInputAction.done,
                  onSubmitted: _request,
                  autofillHints: const [
                    AutofillHints.telephoneNumber,
                    AutofillHints.username,
                  ],
                  validator: (v) => requiredValidator(l10n, v),
                ),
                if (error != null) AuthErrorBanner(error: error!),
                AuthSubmitButton(
                  label: l10n.sendResetCode,
                  busy: busy,
                  onPressed: _request,
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}
