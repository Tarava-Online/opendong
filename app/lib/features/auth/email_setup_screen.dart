import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'auth_widgets.dart';

/// Seconds before "resend" is offered again.
const int kResendCooldownSeconds = 60;

/// Stage 1 asks for the address and the current password, stage 2 for the
/// 6-digit code that was mailed to it.
///
/// Used twice (ADR-0003): as the mandatory step until the account has a
/// verified email, where the router keeps the user and only "log out" leaves;
/// and, with [changing], from the profile to replace a verified email.
///
/// The password stays only in this screen's text controller, so that "resend"
/// can send it again. It is never persisted or logged.
class EmailSetupScreen extends ConsumerStatefulWidget {
  const EmailSetupScreen({this.changing = false, super.key});

  /// Opened from the profile: it can be left, and closes itself on success.
  final bool changing;

  @override
  ConsumerState<EmailSetupScreen> createState() => _EmailSetupScreenState();
}

class _EmailSetupScreenState extends ConsumerState<EmailSetupScreen>
    with AuthFormState<EmailSetupScreen> {
  final _email = TextEditingController();
  final _password = TextEditingController();
  final _code = TextEditingController();
  Timer? _timer;
  int _remaining = 0;
  late bool _codeStage;

  @override
  void initState() {
    super.initState();
    // A code may already be on its way (the user came back to the app).
    _codeStage = ref.read(authControllerProvider).user?.pendingEmail != null;
  }

  @override
  void dispose() {
    _timer?.cancel();
    _email.dispose();
    _password.dispose();
    _code.dispose();
    super.dispose();
  }

  AuthController get _auth => ref.read(authControllerProvider.notifier);

  void _startCountdown() {
    _timer?.cancel();
    setState(() => _remaining = kResendCooldownSeconds);
    _timer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted) return;
      setState(() => _remaining--);
      if (_remaining <= 0) t.cancel();
    });
  }

  Future<void> _sendEmail() async {
    final ok = await submit(
      () => _auth.setEmail(
        _email.text.trim(),
        currentPassword: _password.text,
      ),
    );
    if (ok && mounted) {
      setState(() {
        _codeStage = true;
        _code.clear();
      });
      _startCountdown();
    }
  }

  Future<void> _resend() async {
    final pending = ref.read(authControllerProvider).user?.pendingEmail;
    if (pending == null || busy || _remaining > 0) return;
    // The screen was recreated since the code was sent (app restart): the
    // password has to be typed again.
    if (_password.text.isEmpty) {
      _changeEmail();
      return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await _auth.setEmail(pending, currentPassword: _password.text);
      if (mounted) _startCountdown();
    } on ApiException catch (e) {
      if (mounted) setState(() => error = e);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  void _changeEmail() {
    _timer?.cancel();
    setState(() {
      _remaining = 0;
      _codeStage = false;
      error = null;
      _password.clear();
      _email.text = ref.read(authControllerProvider).user?.pendingEmail ?? _email.text;
    });
  }

  // In the mandatory step the router leaves this screen once the profile has an
  // email; when changing it, the screen closes itself.
  Future<void> _verify() async {
    final ok = await submit(() => _auth.verifyEmail(_code.text.trim()));
    if (ok && mounted && widget.changing) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(AppLocalizations.of(context).emailChanged)),
      );
      await Navigator.of(context).maybePop();
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final pending = ref.watch(authControllerProvider).user?.pendingEmail;
    final shownEmail = pending ?? _email.text.trim();
    return AuthPage(
      appBar: AppBar(
        automaticallyImplyLeading: widget.changing,
        title: Text(
          widget.changing ? l10n.changeEmail : l10n.emailSetupTitle,
        ),
        actions: [
          if (!widget.changing)
            TextButton(
              onPressed: () => _auth.logout(),
              child: Text(l10n.exitAccount),
            ),
        ],
      ),
      children: [
        Text(
          _codeStage ? l10n.emailCodeSentTo(shownEmail) : l10n.emailSetupExplain,
          textDirection: null,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceLg),
        AutofillGroup(
          // Not a login form: never offer to save what was typed here.
          onDisposeAction: AutofillContextAction.cancel,
          child: Form(
            key: formKey,
            child: AuthCard(
              children: _codeStage ? _codeFields(l10n) : _emailFields(l10n),
            ),
          ),
        ),
      ],
    );
  }

  List<Widget> _emailFields(AppLocalizations l10n) => [
    AuthTextField(
      label: l10n.emailLabel,
      controller: _email,
      ltr: true,
      keyboardType: TextInputType.emailAddress,
      textInputAction: TextInputAction.next,
      autofillHints: const [AutofillHints.email],
      validator: (v) => requiredValidator(l10n, v),
    ),
    AuthPasswordField(
      label: l10n.currentPasswordLabel,
      controller: _password,
      textInputAction: TextInputAction.done,
      onSubmitted: _sendEmail,
      autofillHints: const [AutofillHints.password],
      // Not trimmed: spaces are part of a password.
      validator: (v) => (v == null || v.isEmpty) ? l10n.fieldRequired : null,
    ),
    if (error != null) AuthErrorBanner(error: error!),
    AuthSubmitButton(label: l10n.sendCodeButton, busy: busy, onPressed: _sendEmail),
  ];

  List<Widget> _codeFields(AppLocalizations l10n) => [
    AuthTextField(
      label: l10n.codeLabel,
      controller: _code,
      ltr: true,
      monospace: true,
      keyboardType: TextInputType.number,
      textInputAction: TextInputAction.done,
      onSubmitted: _verify,
      autofillHints: const [AutofillHints.oneTimeCode],
      validator: (v) => requiredValidator(l10n, v),
    ),
    if (error != null) AuthErrorBanner(error: error!),
    AuthSubmitButton(label: l10n.verifyButton, busy: busy, onPressed: _verify),
    Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        TextButton(
          onPressed: (busy || _remaining > 0) ? null : _resend,
          child: Text(
            _remaining > 0 ? l10n.resendCodeIn(_remaining) : l10n.resendCode,
          ),
        ),
        TextButton(onPressed: _changeEmail, child: Text(l10n.changeEmail)),
      ],
    ),
  ];
}
