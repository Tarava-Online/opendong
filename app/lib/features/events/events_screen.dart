import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../auth/auth_error_text.dart';
import '../groups/group_switcher.dart';

/// The events of the current group (the list itself arrives with E3).
class EventsScreen extends ConsumerWidget {
  const EventsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final state = ref.watch(groupsControllerProvider);
    final refresh = ref.read(groupsControllerProvider.notifier).refresh;
    final error = state.error;
    final hasGroup = state.current != null;
    return Scaffold(
      appBar: AppBar(
        title: hasGroup ? const GroupSwitcher() : Text(l10n.navEvents),
      ),
      body: hasGroup
          ? RefreshIndicator(
              onRefresh: refresh,
              child: const CustomScrollView(
                physics: AlwaysScrollableScrollPhysics(),
                slivers: [SliverFillRemaining()],
              ),
            )
          : Center(
              child: error == null
                  ? const CircularProgressIndicator()
                  : Padding(
                      padding: EdgeInsets.all(tokens.pageMargin),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(
                            l10n.groupsLoadFailed,
                            textAlign: TextAlign.center,
                          ),
                          Text(
                            authErrorText(l10n, error),
                            textAlign: TextAlign.center,
                          ),
                          TextButton(
                            onPressed: refresh,
                            child: Text(l10n.retryButton),
                          ),
                        ],
                      ),
                    ),
            ),
    );
  }
}
