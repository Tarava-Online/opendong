import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';

/// How long "Later" hides the card.
const Duration kEmailCardHideFor = Duration(days: 7);

/// The time the reminder logic reads; tests replace it.
final emailCardClockProvider = Provider<DateTime Function()>(
  (ref) => DateTime.now,
);

/// A dismissible reminder on the events home for an account without a
/// verified email (ADR-0018): without one the password cannot be recovered.
/// Nothing is shown, and nothing read from storage, for an account that has one.
class EmailReminderCard extends ConsumerWidget {
  const EmailReminderCard({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final lacksEmail = ref.watch(
      authControllerProvider.select((auth) => auth.lacksEmail),
    );
    return lacksEmail ? const _Reminder() : const SizedBox.shrink();
  }
}

class _Reminder extends ConsumerStatefulWidget {
  const _Reminder();

  @override
  ConsumerState<_Reminder> createState() => _ReminderState();
}

class _ReminderState extends ConsumerState<_Reminder> {
  /// False until the stored time has been read: the card never flashes.
  bool _loaded = false;
  DateTime? _hiddenUntil;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final until = await ref.read(sessionStoreProvider).readEmailCardHiddenUntil();
    if (!mounted) return;
    setState(() {
      _loaded = true;
      _hiddenUntil = until;
    });
  }

  Future<void> _later() async {
    final until = ref.read(emailCardClockProvider)().add(kEmailCardHideFor);
    setState(() => _hiddenUntil = until);
    await ref.read(sessionStoreProvider).saveEmailCardHiddenUntil(until);
  }

  @override
  Widget build(BuildContext context) {
    final until = _hiddenUntil;
    if (!_loaded ||
        (until != null && ref.read(emailCardClockProvider)().isBefore(until))) {
      return const SizedBox.shrink();
    }
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.only(bottom: tokens.spaceLg),
      child: Card(
        color: scheme.secondaryContainer,
        margin: EdgeInsets.zero,
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(AppIcons.key, color: scheme.onSecondaryContainer),
                  SizedBox(width: tokens.spaceMd),
                  Expanded(
                    child: Text(
                      l10n.uxAuthEmailCardText,
                      style: AppTypography.bodyMd.copyWith(
                        color: scheme.onSecondaryContainer,
                      ),
                    ),
                  ),
                ],
              ),
              SizedBox(height: tokens.spaceSm),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: tokens.spaceSm,
                children: [
                  TextButton(
                    onPressed: _later,
                    child: Text(l10n.uxAuthEmailCardLater),
                  ),
                  FilledButton(
                    onPressed: () => context.push(AppRoutes.profileEmail),
                    child: Text(l10n.uxAuthEmailCardAdd),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}
