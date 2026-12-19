/// Payer and guardian consent on the group screen (ADR-0017): the requests
/// that wait for the caller, and the members the caller pays for.
library;

import 'package:flutter/material.dart';

import '../../api/group_models.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'group_widgets.dart';

/// The names of [ids], in their order. An id that is not in [people] is
/// skipped: it is never shown raw.
List<String> _names(
  AppLocalizations l10n,
  List<Person> people,
  Iterable<String> ids,
) {
  final byId = {for (final p in people) p.id: p};
  return [
    for (final id in ids)
      if (byId[id] case final person?) personName(l10n, person),
  ];
}

/// One request that waits for the caller. It says what accepting means and
/// nothing about events or amounts.
class IncomingRequestCard extends StatelessWidget {
  const IncomingRequestCard({
    required this.request,
    required this.people,
    required this.onAccept,
    required this.onDecline,
    super.key,
  });

  final BearerRequest request;
  final List<Person> people;

  /// Null while another change is running.
  final VoidCallback? onAccept;
  final VoidCallback? onDecline;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final asker = personNameById(l10n, people, request.requestedByPersonId);
    final dependents = _names(l10n, people, request.dependentIds);
    final (title, meaning) = switch (request.kind) {
      BearerRequestKind.bearer => (
        l10n.incomingBearerTitle(asker),
        l10n.incomingBearerMeaning,
      ),
      BearerRequestKind.guardian => (
        l10n.incomingGuardianTitle(
          asker,
          _names(l10n, people, [request.personId]).firstOrNull ??
              l10n.someDependent,
        ),
        l10n.incomingGuardianMeaning,
      ),
    };
    return Card(
      margin: EdgeInsets.only(bottom: tokens.spaceMd),
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(title, style: AppTypography.titleMd),
            if (request.kind == BearerRequestKind.bearer &&
                dependents.isNotEmpty) ...[
              SizedBox(height: tokens.spaceSm),
              Text(
                l10n.incomingBearerDependents(dependents.join(l10n.listComma)),
                style: AppTypography.bodyMd,
              ),
            ],
            SizedBox(height: tokens.spaceSm),
            Text(meaning, style: AppTypography.bodySm),
            SizedBox(height: tokens.spaceMd),
            Wrap(
              spacing: tokens.spaceSm,
              runSpacing: tokens.spaceSm,
              children: [
                FilledButton(
                  key: Key('accept-${request.id}'),
                  onPressed: onAccept,
                  child: Text(l10n.acceptBearerRequest),
                ),
                OutlinedButton(
                  key: Key('decline-${request.id}'),
                  onPressed: onDecline,
                  child: Text(l10n.declineBearerRequest),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// The other members whose share the caller pays, with their dependents.
/// Nothing is shown when there are none.
class PayingForCard extends StatelessWidget {
  const PayingForCard({
    required this.people,
    required this.myPersonId,
    required this.onStop,
    super.key,
  });

  final List<Person> people;
  final String myPersonId;

  /// Null while another change is running.
  final void Function(Person member)? onStop;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final members = [
      for (final p in people)
        if (p.isMember && p.id != myPersonId && p.bearerPersonId == myPersonId)
          p,
    ];
    if (members.isEmpty) return const SizedBox.shrink();
    return Card(
      key: const Key('paying-for'),
      margin: EdgeInsets.only(bottom: tokens.spaceMd),
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(l10n.payingForTitle, style: AppTypography.titleMd),
            for (final member in members)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(personName(l10n, member)),
                subtitle: switch ([
                  for (final p in people)
                    if (!p.isMember &&
                        p.guardianPersonId == member.id &&
                        p.bearerPersonId == myPersonId)
                      personName(l10n, p),
                ]) {
                  [] => null,
                  final names => Text(names.join(l10n.listComma)),
                },
                trailing: TextButton(
                  key: Key('stop-paying-${member.id}'),
                  onPressed: onStop == null ? null : () => onStop!(member),
                  child: Text(l10n.stopPaying),
                ),
              ),
          ],
        ),
      ),
    );
  }
}
