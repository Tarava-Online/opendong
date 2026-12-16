import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/group_models.dart';
import '../../games/game_models.dart';
import '../../games/games_api.dart';
import '../../games/games_providers.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../groups/group_widgets.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// The lobby: who plays, teams, bands of the dependents, the nokhodi switch
/// and the start button of the host.
class LobbyView extends ConsumerStatefulWidget {
  const LobbyView({
    required this.room,
    required this.controller,
    required this.groupId,
    super.key,
  });

  final Room room;
  final RoomController controller;
  final String groupId;

  @override
  ConsumerState<LobbyView> createState() => _LobbyViewState();
}

class _LobbyViewState extends ConsumerState<LobbyView> {
  /// People of this phone that are not ticked for joining.
  final Set<String> _skip = {};

  Room get _room => widget.room;

  void _report(GamesException? error) {
    if (error == null || !mounted) return;
    final l10n = AppLocalizations.of(context);
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(gamesErrorText(l10n, error))));
  }

  Future<void> _join(List<Person> joinable) async {
    final ids = [
      for (final p in joinable)
        if (!_skip.contains(p.id)) p.id,
    ];
    if (ids.isEmpty) return;
    _report(await widget.controller.join(ids));
  }

  Future<void> _patch(String playerId, Map<String, Object?> changes) async {
    final error = await widget.controller.patchPlayer(playerId, changes);
    if (error == null || !mounted) return;
    // The level of a child belongs to the phone of the guardian. The chips are
    // off elsewhere; this is for a guardian who changed in the meantime.
    final band =
        error.code == GamesErrors.notAllowed && changes.containsKey('band');
    if (!band) return _report(error);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(AppLocalizations.of(context).gamesErrorBandGuardian),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final people =
        ref.watch(myGamePeopleProvider(widget.groupId)).value ??
        const <Person>[];
    final inRoom = {for (final p in _room.mine) p.id};
    final joinable = [
      for (final p in people)
        if (!inRoom.contains(p.id)) p,
    ];
    final host = _room.player(_room.hostId);
    final busy = widget.controller.state.busy > 0;
    return GamePage(
      children: [
        Text(
          l10n.gamesLobbyHint,
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceMd),
        if (joinable.isNotEmpty) _joinCard(context, joinable, busy),
        SizedBox(height: tokens.spaceMd),
        Text(l10n.gamesPlayersTitle, style: AppTypography.titleMd),
        SizedBox(height: tokens.spaceSm),
        for (final player in _room.players)
          _PlayerTile(
            key: Key('player-${player.id}'),
            room: _room,
            player: player,
            onPatch: (changes) => _patch(player.id, changes),
          ),
        SizedBox(height: tokens.spaceLg),
        if (_room.isHost)
          BigButton(
            key: const Key('lobby-start'),
            label: l10n.gamesStart,
            onPressed: busy ? null : () async {
              _report(await widget.controller.startGame());
            },
          )
        else
          Text(
            l10n.gamesWaitHost(host?.name ?? ''),
            key: const Key('lobby-wait'),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
      ],
    );
  }

  Widget _joinCard(BuildContext context, List<Person> joinable, bool busy) {
    final l10n = AppLocalizations.of(context);
    return Card(
      key: const Key('lobby-join-card'),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(l10n.gamesJoinTitle, style: AppTypography.titleMd),
            for (final p in joinable)
              CheckboxListTile(
                key: Key('join-${p.id}'),
                contentPadding: EdgeInsets.zero,
                value: !_skip.contains(p.id),
                title: Text(personName(l10n, p)),
                onChanged: (on) => setState(
                  () => (on ?? false) ? _skip.remove(p.id) : _skip.add(p.id),
                ),
              ),
            BigButton(
              key: const Key('lobby-join'),
              label: l10n.gamesJoinButton,
              onPressed: busy ? null : () => _join(joinable),
            ),
          ],
        ),
      ),
    );
  }
}

class _PlayerTile extends StatelessWidget {
  const _PlayerTile({
    required this.room,
    required this.player,
    required this.onPatch,
    super.key,
  });

  final Room room;
  final RoomPlayer player;
  final void Function(Map<String, Object?> changes) onPatch;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final mine = room.controls(player.id);
    final editable = !player.left && (room.isHost || mine);
    final teams = room.game == GameIds.pantomime;
    return Card(
      margin: EdgeInsets.only(bottom: tokens.spaceSm),
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceMd),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Wrap(
              spacing: tokens.spaceSm,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  player.name,
                  style: player.left
                      ? AppTypography.titleMd.copyWith(
                          color: scheme.onSurfaceVariant,
                        )
                      : AppTypography.titleMd,
                ),
                if (player.id == room.hostId) Pill(label: l10n.gamesHostBadge),
                if (mine) Pill(label: l10n.youBadge),
                if (player.dependent) Pill(label: l10n.dependentBadge),
                if (player.left) Pill(label: l10n.gamesLeft),
              ],
            ),
            if (teams && !player.left) _teams(context, editable),
            if (player.dependent && !player.left) _bands(context, mine),
            if (!player.left) _nokhodi(context, editable),
          ],
        ),
      ),
    );
  }

  Widget _teams(BuildContext context, bool editable) {
    final l10n = AppLocalizations.of(context);
    final options = <int?>[0, 1, null];
    return Wrap(
      spacing: 8,
      children: [
        for (final team in options)
          ChoiceChip(
            key: Key('team-${player.id}-${team ?? 'none'}'),
            label: Text(
              team == null ? l10n.gamesTeamNone : l10n.gamesTeamN(team + 1),
            ),
            selected: player.team == team,
            onSelected: editable && player.team != team
                ? (_) => onPatch({'team': team})
                : null,
          ),
      ],
    );
  }

  Widget _bands(BuildContext context, bool editable) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(l10n.gamesBandLabel, style: AppTypography.labelLg),
        Wrap(
          spacing: 8,
          children: [
            for (final band in Bands.choices)
              ChoiceChip(
                key: Key('band-${player.id}-$band'),
                label: Text(bandName(l10n, band)),
                selected: player.band == band,
                onSelected: editable && player.band != band
                    ? (_) => onPatch({'band': band})
                    : null,
              ),
          ],
        ),
        Text(
          bandHint(l10n, player.band),
          key: Key('band-hint-${player.id}'),
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
      ],
    );
  }

  Widget _nokhodi(BuildContext context, bool editable) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return MergeSemantics(
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 48),
        child: Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(l10n.gamesNokhodi, style: AppTypography.labelLg),
                  Text(
                    l10n.gamesNokhodiHint,
                    style: AppTypography.bodySm.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
            Switch(
              key: Key('nokhodi-${player.id}'),
              value: player.nokhodi,
              onChanged: editable ? (v) => onPatch({'nokhodi': v}) : null,
            ),
          ],
        ),
      ),
    );
  }
}
