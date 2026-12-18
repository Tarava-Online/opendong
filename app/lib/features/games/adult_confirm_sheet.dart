import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../auth/auth_providers.dart';
import '../../games/games_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';

/// Asks the account to confirm that it is of age. True once the server has
/// taken the confirmation (and the profile and the games catalog are read
/// again); false when the sheet was cancelled, which changes nothing.
Future<bool> confirmAdultAge(BuildContext context) async {
  final done = await showModalBottomSheet<bool>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: Theme.of(context).colorScheme.surfaceContainerHigh,
    builder: (_) => const AdultConfirmSheet(),
  );
  return done ?? false;
}

/// The age confirmation: a tick that must be set before «تأیید» works.
class AdultConfirmSheet extends ConsumerStatefulWidget {
  const AdultConfirmSheet({super.key});

  @override
  ConsumerState<AdultConfirmSheet> createState() => _AdultConfirmSheetState();
}

class _AdultConfirmSheetState extends ConsumerState<AdultConfirmSheet> {
  bool _ticked = false;
  bool _busy = false;
  String? _error;

  Future<void> _confirm() async {
    final l10n = AppLocalizations.of(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref.read(authControllerProvider.notifier).confirmAdult();
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = authErrorText(l10n, e);
      });
      return;
    }
    // Every games catalog answers differently now.
    ref.invalidate(gamesHomeProvider);
    if (mounted) Navigator.of(context).pop(true);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Material(
      key: const Key('adult-sheet-surface'),
      color: scheme.surfaceContainerHigh,
      child: SafeArea(
      child: SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(
          tokens.pageMargin,
          tokens.spaceMd,
          tokens.pageMargin,
          tokens.pageMargin + MediaQuery.of(context).viewInsets.bottom,
        ),
        child: Column(
          key: const Key('adult-sheet'),
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              l10n.adultConfirmTitle,
              key: const Key('adult-sheet-title'),
              style: AppTypography.headlineMd.copyWith(color: scheme.onSurface),
            ),
            SizedBox(height: tokens.spaceSm),
            Text(
              l10n.adultConfirmBody,
              style: AppTypography.bodyMd.copyWith(color: scheme.onSurface),
            ),
            SizedBox(height: tokens.spaceSm),
            CheckboxListTile(
              key: const Key('adult-sheet-check'),
              contentPadding: EdgeInsets.zero,
              controlAffinity: ListTileControlAffinity.leading,
              value: _ticked,
              title: Text(
                l10n.adultConfirmCheck,
                style: AppTypography.bodyMd.copyWith(color: scheme.onSurface),
              ),
              onChanged: _busy
                  ? null
                  : (on) => setState(() => _ticked = on ?? false),
            ),
            if (_error != null)
              Padding(
                padding: EdgeInsets.only(bottom: tokens.spaceSm),
                child: Text(
                  _error!,
                  key: const Key('adult-sheet-error'),
                  style: AppTypography.bodyMd.copyWith(color: scheme.error),
                ),
              ),
            FilledButton(
              key: const Key('adult-sheet-confirm'),
              onPressed: _ticked && !_busy ? _confirm : null,
              style: FilledButton.styleFrom(
                disabledBackgroundColor: scheme.onSurface.withValues(
                  alpha: 0.12,
                ),
                disabledForegroundColor: scheme.onSurface.withValues(
                  alpha: 0.6,
                ),
              ),
              child: Text(l10n.adultConfirmButton),
            ),
            TextButton(
              key: const Key('adult-sheet-cancel'),
              onPressed: _busy ? null : () => Navigator.of(context).pop(false),
              child: Text(l10n.cancelButton),
            ),
          ],
        ),
      ),
      ),
    );
  }
}
