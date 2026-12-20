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
import 'adult_confirm_sheet.dart';
import 'fun_badge.dart';
import 'game_style.dart';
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

  /// An adult room takes only members who have their own account: no guests
  /// and no dependents.
  bool get _adultRoom => _room.level == Levels.adult;

  /// The server starts these rooms by itself; only pantomime and esm famil
  /// wait for the host.
  bool get _startsItself =>
      _room.game == GameIds.chance || _room.game == GameIds.truthDare;

  int get _activePlayers => _room.players.where((p) => !p.left).length;

  void _report(GamesException? error) {
    if (error == null || !mounted) return;
    final l10n = AppLocalizations.of(context);
    final text =
        error.code == GamesErrors.levelNotAllowed && _adultRoom
        ? l10n.gamesErrorAdultLobby
        : gamesErrorText(l10n, error);
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(text)));
  }

  /// Runs [call]; when the account has not confirmed its age the sheet comes
  /// once and the call is made once more. A cancelled sheet does nothing.
  Future<void> _withAgeCheck(Future<GamesException?> Function() call) async {
    var error = await call();
    if (error?.code == GamesErrors.adultConfirmationRequired && mounted) {
      if (!await confirmAdultAge(context) || !mounted) return;
      error = await call();
    }
    _report(error);
  }

  Future<void> _join(List<Person> joinable) async {
    final ids = [
      for (final p in joinable)
        if (!_skip.contains(p.id)) p.id,
    ];
    if (ids.isEmpty) return;
    await _withAgeCheck(() => widget.controller.join(ids));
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

  Future<void> _addGuest() async {
    final guest = await showDialog<({String name, String band})>(
      context: context,
      builder: (_) => const GuestDialog(),
    );
    if (guest == null) return;
    _report(await widget.controller.addGuest(guest.name, guest.band));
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
        if (!inRoom.contains(p.id) && (!_adultRoom || p.isMe)) p,
    ];
    final host = _room.player(_room.hostId);
    final busy = widget.controller.state.busy > 0;
    return GamePage(
      children: [
        Row(
          key: const Key('lobby-game'),
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(16),
              child: SizedBox.square(
                key: const Key('lobby-game-tile'),
                dimension: 64,
                child: TileImage(
                  GameTiles.of(_room.game, mode: roomMode(_room)),
                ),
              ),
            ),
            SizedBox(width: tokens.spaceMd),
            Expanded(
              child: Text(
                roomTitle(l10n, _room),
                key: const Key('lobby-game-title'),
                style: AppTypography.headlineMd,
              ),
            ),
            if (_adultRoom) ...[
              SizedBox(width: tokens.spaceSm),
              FunBadge(
                key: const Key('lobby-spicy-badge'),
                label: l10n.gamesAdultBadge,
              ),
            ],
          ],
        ),
        SizedBox(height: tokens.spaceMd),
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
            onRemove: () async =>
                _report(await widget.controller.removePlayer(player.id)),
          ),
        // A guest comes with a member who plays here.
        if (!_adultRoom && _room.mine.any((p) => !p.dependent && !p.left))
          OutlinedButton.icon(
            key: const Key('lobby-guest'),
            onPressed: busy ? null : _addGuest,
            icon: const Icon(Icons.person_add_alt),
            label: Text(l10n.gamesGuestAdd),
          ),
        SizedBox(height: tokens.spaceLg),
        if (_startsItself)
          Text(
            _room.game == GameIds.truthDare && _activePlayers < 2
                ? l10n.uxGamesWaitSecond
                : l10n.uxGamesStartsItself,
            key: const Key('lobby-auto'),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          )
        else if (_room.isHost)
          BigButton(
            key: const Key('lobby-start'),
            label: l10n.uxGamesStartAll,
            onPressed: busy
                ? null
                : () => _withAgeCheck(widget.controller.startGame),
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

/// The name and the level of a guest.
class GuestDialog extends StatefulWidget {
  const GuestDialog({super.key});

  @override
  State<GuestDialog> createState() => _GuestDialogState();
}

class _GuestDialogState extends State<GuestDialog> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  String _band = Bands.adult;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  void _save() {
    if (!_form.currentState!.validate()) return;
    Navigator.of(context).pop((name: _name.text.trim(), band: _band));
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return AlertDialog(
      title: Text(l10n.gamesGuestAdd),
      scrollable: true,
      content: Form(
        key: _form,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(l10n.gamesGuestHint, style: AppTypography.bodyMd),
            SizedBox(height: tokens.spaceMd),
            TextFormField(
              key: const Key('guest-name'),
              controller: _name,
              autofocus: true,
              maxLength: 64,
              decoration: InputDecoration(labelText: l10n.gamesGuestName),
              validator: (v) =>
                  (v ?? '').trim().isEmpty ? l10n.fieldRequired : null,
              onFieldSubmitted: (_) => _save(),
            ),
            Text(l10n.gamesBandLabel, style: AppTypography.labelLg),
            Wrap(
              spacing: 8,
              children: [
                for (final band in Bands.choices)
                  ChoiceChip(
                    key: Key('guest-band-$band'),
                    label: Text(bandName(l10n, band)),
                    selected: _band == band,
                    onSelected: (_) => setState(() => _band = band),
                  ),
              ],
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(l10n.cancelButton),
        ),
        FilledButton(
          key: const Key('guest-save'),
          onPressed: _save,
          child: Text(l10n.gamesGuestSave),
        ),
      ],
    );
  }
}

class _PlayerTile extends StatelessWidget {
  const _PlayerTile({
    required this.room,
    required this.player,
    required this.onPatch,
    required this.onRemove,
    super.key,
  });

  final Room room;
  final RoomPlayer player;
  final void Function(Map<String, Object?> changes) onPatch;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final mine = room.controls(player.id);
    final editable = !player.left && (room.isHost || mine);
    final teams = room.game == GameIds.pantomime;
    final dice =
        room.game == GameIds.chance && room.options['mode'] == ChanceView.dice;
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
                if (mine && !player.guest) Pill(label: l10n.youBadge),
                if (player.guest)
                  Pill(label: l10n.gamesGuestBadge)
                else if (player.dependent)
                  Pill(label: l10n.dependentBadge),
                if (player.left) Pill(label: l10n.gamesLeft),
              ],
            ),
            if (teams && !player.left) _teams(context, editable),
            if (player.dependent && !player.left) _bands(context, mine),
            if (!player.left)
              _switch(
                context,
                key: Key('nokhodi-${player.id}'),
                title: l10n.gamesNokhodi,
                hint: l10n.gamesNokhodiHint,
                value: player.nokhodi,
                onChanged: editable ? (v) => onPatch({'nokhodi': v}) : null,
              ),
            if (dice && !player.left)
              _switch(
                context,
                key: Key('driver-${player.id}'),
                title: l10n.gamesDriver,
                hint: l10n.gamesDriverHint,
                value: player.driver,
                onChanged: editable ? (v) => onPatch({'driver': v}) : null,
              ),
            if (player.guest && mine && !player.left)
              TextButton(
                key: Key('guest-remove-${player.id}'),
                onPressed: onRemove,
                child: Text(l10n.gamesGuestRemove),
              ),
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

  Widget _switch(
    BuildContext context, {
    required Key key,
    required String title,
    required String hint,
    required bool value,
    required ValueChanged<bool>? onChanged,
  }) {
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
                  Text(title, style: AppTypography.labelLg),
                  Text(
                    hint,
                    style: AppTypography.bodySm.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
            Switch(key: key, value: value, onChanged: onChanged),
          ],
        ),
      ),
    );
  }
}
