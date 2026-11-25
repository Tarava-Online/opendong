import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_models.dart';
import '../../auth/auth_providers.dart';
import '../../core/payment.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_widgets.dart';
import 'platform_services.dart';
import 'profile_widgets.dart';

/// Display name limit of the contract, in Unicode code points.
const int kDisplayNameMaxLength = 64;

String? displayNameValidator(AppLocalizations l10n, String? value) {
  final name = (value ?? '').trim();
  if (name.isEmpty) return l10n.fieldRequired;
  final hasControl = name.runes.any(
    (r) => r < 0x20 || (r >= 0x7F && r <= 0x9F),
  );
  return name.runes.length > kDisplayNameMaxLength || hasControl
      ? l10n.displayNameInvalid
      : null;
}

/// Empty is allowed: it clears the stored value.
String? cardValidator(AppLocalizations l10n, String? value) {
  final card = normalizeAccountInput(value ?? '');
  return card.isEmpty || isValidCardNumber(card) ? null : l10n.cardInvalid;
}

/// Empty is allowed: it clears the stored value.
String? ibanValidator(AppLocalizations l10n, String? value) {
  final iban = normalizeAccountInput(value ?? '');
  return iban.isEmpty || isValidIranianIban(iban) ? null : l10n.ibanInvalid;
}

/// Display name and the account that receives payments.
class ProfileEditScreen extends ConsumerStatefulWidget {
  const ProfileEditScreen({super.key});

  @override
  ConsumerState<ProfileEditScreen> createState() => _ProfileEditScreenState();
}

class _ProfileEditScreenState extends ConsumerState<ProfileEditScreen>
    with AuthFormState<ProfileEditScreen> {
  late final TextEditingController _name;
  late final TextEditingController _card;
  late final TextEditingController _iban;

  /// The profile the form was filled from. Changes are measured against it, so
  /// that a field the user did not touch is never overwritten.
  Me? _initial;

  @override
  void initState() {
    super.initState();
    final user = _initial = ref.read(authControllerProvider).user;
    _name = TextEditingController(text: user?.displayName ?? '');
    _card = TextEditingController(text: groupByFour(user?.paymentCard ?? ''));
    _iban = TextEditingController(text: groupByFour(user?.iban ?? ''));
  }

  @override
  void dispose() {
    _name.dispose();
    _card.dispose();
    _iban.dispose();
    super.dispose();
  }

  /// Only the fields the user changed; null clears one.
  Map<String, String?> _changes() {
    final user = _initial;
    if (user == null) return const {};
    final name = _name.text.trim();
    String? account(TextEditingController c) {
      final value = normalizeAccountInput(c.text);
      return value.isEmpty ? null : value;
    }

    final card = account(_card);
    final iban = account(_iban);
    return {
      if (name != user.displayName) 'display_name': name,
      if (card != user.paymentCard) 'payment_card': card,
      if (iban != user.iban) 'iban': iban,
    };
  }

  Future<void> _save() async {
    final ok = await submit(() async {
      final changes = _changes();
      // The server refuses an empty change.
      if (changes.isEmpty) return;
      await ref.read(authControllerProvider.notifier).updateProfile(changes);
    });
    if (ok && mounted) {
      showMessage(context, AppLocalizations.of(context).profileSaved);
      await Navigator.of(context).maybePop();
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final note = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    return SecureScreen(
      child: AuthPage(
        appBar: AppBar(title: Text(l10n.editProfileTitle)),
        children: [
          Form(
            key: formKey,
            child: AuthCard(
              children: [
                AuthTextField(
                  label: l10n.displayNameLabel,
                  controller: _name,
                  textInputAction: TextInputAction.next,
                  validator: (v) => displayNameValidator(l10n, v),
                ),
                AuthTextField(
                  label: l10n.paymentCardLabel,
                  controller: _card,
                  ltr: true,
                  keyboardType: TextInputType.number,
                  textInputAction: TextInputAction.next,
                  inputFormatters: [GroupedAccountFormatter.card()],
                  validator: (v) => cardValidator(l10n, v),
                ),
                AuthTextField(
                  label: l10n.ibanLabel,
                  controller: _iban,
                  ltr: true,
                  keyboardType: TextInputType.visiblePassword,
                  textInputAction: TextInputAction.done,
                  onSubmitted: _save,
                  inputFormatters: [GroupedAccountFormatter.iban()],
                  validator: (v) => ibanValidator(l10n, v),
                ),
                SizedBox(
                  width: double.infinity,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(l10n.paymentPrivacyNote, style: note),
                      SizedBox(height: tokens.spaceXs),
                      Text(l10n.clearFieldHint, style: note),
                    ],
                  ),
                ),
                if (error != null) AuthErrorBanner(error: error!),
                AuthSubmitButton(
                  label: l10n.saveButton,
                  busy: busy,
                  onPressed: _save,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
