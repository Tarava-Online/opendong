import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'auth_error_text.dart';

/// Password rule checked on the client: 8..128 Unicode code points. The server
/// stays the authority (it also refuses a password equal to the number).
const int kPasswordMinLength = 8;
const int kPasswordMaxLength = 128;

String? requiredValidator(AppLocalizations l10n, String? value) =>
    (value == null || value.trim().isEmpty) ? l10n.fieldRequired : null;

String? newPasswordValidator(AppLocalizations l10n, String? value) {
  if (value == null || value.isEmpty) return l10n.fieldRequired;
  final length = value.runes.length;
  if (length < kPasswordMinLength || length > kPasswordMaxLength) {
    return l10n.passwordLengthError;
  }
  return null;
}

String? confirmValidator(
  AppLocalizations l10n,
  String? value,
  String original,
) {
  if (value == null || value.isEmpty) return l10n.fieldRequired;
  return value == original ? null : l10n.passwordMismatch;
}

/// Tells Android the form was submitted successfully so it can offer to save
/// the username and password fields of the surrounding `AutofillGroup`.
void finishAutofill({required bool save}) =>
    TextInput.finishAutofillContext(shouldSave: save);

/// Scrollable, centred page used by every auth screen (16 px page margin).
class AuthPage extends StatelessWidget {
  const AuthPage({required this.children, this.appBar, super.key});

  final PreferredSizeWidget? appBar;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Scaffold(
      appBar: appBar,
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: EdgeInsets.all(tokens.pageMargin),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 480),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: children,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// surface-container-lowest card, outline-variant border, radius 20, padding 24.
class AuthCard extends StatelessWidget {
  const AuthCard({required this.children, super.key});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final spaced = <Widget>[];
    for (final child in children) {
      if (spaced.isNotEmpty) spaced.add(SizedBox(height: tokens.spaceLg));
      spaced.add(child);
    }
    return DecoratedBox(
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(tokens.radiusXl),
        border: Border.all(color: scheme.outlineVariant),
      ),
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceXl),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: spaced,
        ),
      ),
    );
  }
}

/// Label above a filled, radius-12 input.
class AuthTextField extends StatelessWidget {
  const AuthTextField({
    required this.label,
    required this.controller,
    this.validator,
    this.autofillHints,
    this.keyboardType,
    this.textInputAction,
    this.onSubmitted,
    this.ltr = false,
    this.obscure = false,
    this.suffixIcon,
    this.monospace = false,
    this.inputFormatters,
    super.key,
  });

  final String label;
  final TextEditingController controller;
  final FormFieldValidator<String>? validator;
  final Iterable<String>? autofillHints;
  final TextInputType? keyboardType;
  final TextInputAction? textInputAction;
  final VoidCallback? onSubmitted;

  /// Force left-to-right entry (phone numbers, codes, passwords).
  final bool ltr;
  final bool obscure;
  final Widget? suffixIcon;
  final bool monospace;
  final List<TextInputFormatter>? inputFormatters;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final radius = BorderRadius.circular(tokens.radiusMd);
    OutlineInputBorder border(Color color, [double width = 1]) =>
        OutlineInputBorder(
          borderRadius: radius,
          borderSide: color == Colors.transparent
              ? BorderSide.none
              : BorderSide(color: color, width: width),
        );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          label,
          style: AppTypography.labelLg.copyWith(color: scheme.onSurface),
        ),
        SizedBox(height: tokens.spaceSm),
        TextFormField(
          controller: controller,
          validator: validator,
          autofillHints: autofillHints,
          keyboardType: keyboardType,
          textInputAction: textInputAction,
          onFieldSubmitted: onSubmitted == null ? null : (_) => onSubmitted!(),
          obscureText: obscure,
          inputFormatters: inputFormatters,
          enableIMEPersonalizedLearning: false,
          // Never learn or suggest what the user types in a credential field.
          enableSuggestions: false,
          autocorrect: false,
          textDirection: ltr ? TextDirection.ltr : null,
          textAlign: ltr ? TextAlign.left : TextAlign.start,
          style: AppTypography.bodyMd.copyWith(
            color: scheme.onSurface,
            fontFamily: monospace ? 'monospace' : null,
          ),
          decoration: InputDecoration(
            filled: true,
            fillColor: scheme.surfaceContainerLow,
            suffixIcon: suffixIcon,
            contentPadding: EdgeInsets.symmetric(
              horizontal: tokens.spaceLg,
              vertical: tokens.spaceMd,
            ),
            border: border(Colors.transparent),
            enabledBorder: border(Colors.transparent),
            focusedBorder: border(scheme.primary, 2),
            errorBorder: border(scheme.error),
            focusedErrorBorder: border(scheme.error, 2),
          ),
        ),
      ],
    );
  }
}

/// LTR password field with a visibility toggle.
class AuthPasswordField extends StatefulWidget {
  const AuthPasswordField({
    required this.label,
    required this.controller,
    required this.autofillHints,
    this.validator,
    this.textInputAction,
    this.onSubmitted,
    super.key,
  });

  final String label;
  final TextEditingController controller;
  final Iterable<String> autofillHints;
  final FormFieldValidator<String>? validator;
  final TextInputAction? textInputAction;
  final VoidCallback? onSubmitted;

  @override
  State<AuthPasswordField> createState() => _AuthPasswordFieldState();
}

class _AuthPasswordFieldState extends State<AuthPasswordField> {
  bool _visible = false;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AuthTextField(
      label: widget.label,
      controller: widget.controller,
      validator: widget.validator,
      autofillHints: widget.autofillHints,
      textInputAction: widget.textInputAction,
      onSubmitted: widget.onSubmitted,
      keyboardType: TextInputType.visiblePassword,
      ltr: true,
      obscure: !_visible,
      suffixIcon: IconButton(
        tooltip: _visible ? l10n.hidePassword : l10n.showPassword,
        icon: Icon(_visible ? AppIcons.visibilityOff : AppIcons.visibility),
        onPressed: () => setState(() => _visible = !_visible),
      ),
    );
  }
}

/// Checkbox with a tappable label. Not a `CheckboxListTile`: a ListTile inside
/// the card's coloured DecoratedBox hides its ink and trips a framework assert.
class AuthCheckboxRow extends StatelessWidget {
  const AuthCheckboxRow({
    required this.value,
    required this.onChanged,
    required this.label,
    super.key,
  });

  final bool value;
  final ValueChanged<bool> onChanged;
  final String label;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: () => onChanged(!value),
      borderRadius: BorderRadius.circular(8),
      child: Row(
        children: [
          Checkbox(value: value, onChanged: (v) => onChanged(v ?? false)),
          Expanded(child: Text(label, style: AppTypography.bodyMd)),
        ],
      ),
    );
  }
}

class AuthErrorBanner extends StatelessWidget {
  const AuthErrorBanner({required this.error, super.key});

  final ApiException error;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Semantics(
      liveRegion: true,
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: scheme.errorContainer,
          borderRadius: BorderRadius.circular(tokens.radiusMd),
        ),
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceMd),
          child: Text(
            authErrorText(AppLocalizations.of(context), error),
            style: AppTypography.bodyMd.copyWith(color: scheme.onErrorContainer),
          ),
        ),
      ),
    );
  }
}

class AuthSubmitButton extends StatelessWidget {
  const AuthSubmitButton({
    required this.label,
    required this.busy,
    required this.onPressed,
    super.key,
  });

  final String label;
  final bool busy;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return FilledButton(
      onPressed: busy ? null : onPressed,
      child: busy
          ? const SizedBox.square(
              dimension: 20,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          : Text(label),
    );
  }
}

/// Shared form plumbing: validate, run [submit], show the mapped error, call
/// `finishAutofillContext` on success.
mixin AuthFormState<T extends ConsumerStatefulWidget> on ConsumerState<T> {
  final formKey = GlobalKey<FormState>();
  bool busy = false;
  ApiException? error;

  /// Returns true only when the form validated and [action] succeeded.
  Future<bool> submit(
    Future<void> Function() action, {
    bool Function()? saveCredentials,
  }) async {
    if (busy || !(formKey.currentState?.validate() ?? false)) return false;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await action();
      if (saveCredentials != null) finishAutofill(save: saveCredentials());
      return true;
    } on ApiException catch (e) {
      if (mounted) setState(() => error = e);
      return false;
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }
}
