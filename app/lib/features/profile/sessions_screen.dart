import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';

import '../../api/api_error.dart';
import '../../api/api_models.dart';
import '../../auth/auth_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import 'profile_widgets.dart';

/// Active devices: revoke one, or every other one.
class SessionsScreen extends ConsumerStatefulWidget {
  const SessionsScreen({super.key});

  @override
  ConsumerState<SessionsScreen> createState() => _SessionsScreenState();
}

class _SessionsScreenState extends ConsumerState<SessionsScreen> {
  List<Session>? _sessions;
  ApiException? _loadError;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final api = ref.read(authApiProvider);
    try {
      final sessions = await api.sessions();
      if (mounted) {
        setState(() {
          _sessions = sessions;
          _loadError = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _loadError = e);
    }
  }

  /// Runs a revocation, then shows the list as the server now has it (also
  /// after a failure: a 404 means the session is already gone).
  Future<void> _revoke(Future<void> Function() action) async {
    setState(() => _busy = true);
    try {
      await action();
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    }
    if (!mounted) return;
    await _load();
    if (mounted) setState(() => _busy = false);
  }

  Future<void> _revokeOne(Session session) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(authApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.revokeSessionQuestion(session.deviceName),
      confirmLabel: l10n.confirmButton,
    );
    if (confirmed && mounted) {
      await _revoke(() => api.revokeSession(session.id));
    }
  }

  Future<void> _revokeOthers() async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(authApiProvider);
    final confirmed = await confirmDialog(
      context,
      title: l10n.revokeOthersQuestion,
      confirmLabel: l10n.confirmButton,
    );
    if (confirmed && mounted) await _revoke(api.revokeOtherSessions);
  }

  /// The current session is not revoked here: leaving it is a logout.
  Future<void> _logout() async {
    final l10n = AppLocalizations.of(context);
    final auth = ref.read(authControllerProvider.notifier);
    final confirmed = await confirmDialog(
      context,
      title: l10n.logoutQuestion,
      confirmLabel: l10n.logout,
    );
    if (confirmed) await auth.logout();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final sessions = _sessions;
    final error = _loadError;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.sessionsTitle)),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: _load,
          child: ListView(
            padding: EdgeInsets.all(tokens.pageMargin),
            children: [
              if (error != null) ...[
                Text(
                  authErrorText(l10n, error),
                  textAlign: TextAlign.center,
                  style: AppTypography.bodyMd.copyWith(color: scheme.error),
                ),
                TextButton(onPressed: _load, child: Text(l10n.retryButton)),
              ],
              if (sessions == null && error == null)
                const Center(child: CircularProgressIndicator()),
              if (sessions != null) ...[
                for (final session in sessions) ...[
                  _SessionCard(
                    session: session,
                    onRevoke: _busy ? null : () => _revokeOne(session),
                    onLogout: _busy ? null : _logout,
                  ),
                  SizedBox(height: tokens.spaceSm),
                ],
                if (sessions.any((s) => !s.current)) ...[
                  SizedBox(height: tokens.spaceSm),
                  OutlinedButton(
                    onPressed: _busy ? null : _revokeOthers,
                    child: Text(l10n.revokeOthers),
                  ),
                ],
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _SessionCard extends StatelessWidget {
  const _SessionCard({
    required this.session,
    required this.onRevoke,
    required this.onLogout,
  });

  final Session session;
  final VoidCallback? onRevoke;
  final VoidCallback? onLogout;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final lastSeen = DateFormat.yMMMd(
      l10n.localeName,
    ).add_Hm().format(session.lastSeenAt.toLocal());
    final note = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    final platform = session.platform == 'android'
        ? l10n.platformAndroid
        : session.platform;
    return Card(
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Icon(AppIcons.smartphone),
            SizedBox(width: tokens.spaceMd),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(session.deviceName, style: AppTypography.titleMd),
                  Text(platform, style: note),
                  Text(l10n.lastSeen(lastSeen), style: note),
                  if (session.current) ...[
                    SizedBox(height: tokens.spaceXs),
                    Badge(
                      backgroundColor: scheme.secondaryContainer,
                      textColor: scheme.onSecondaryContainer,
                      label: Text(l10n.thisDevice),
                    ),
                  ],
                  Align(
                    alignment: AlignmentDirectional.centerEnd,
                    child: session.current
                        ? TextButton(
                            onPressed: onLogout,
                            child: Text(l10n.logout),
                          )
                        : TextButton(
                            onPressed: onRevoke,
                            child: Text(l10n.revokeSession),
                          ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
