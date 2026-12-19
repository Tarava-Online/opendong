import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../billing/billing_providers.dart';
import '../../billing/gift_providers.dart';
import '../../games/game_models.dart';
import '../../games/games_api.dart';
import '../../games/games_providers.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../../theme/skin_widgets.dart';
import '../fal/fal_author.dart';
import '../profile/profile_widgets.dart';
import 'adult_confirm_sheet.dart';
import 'game_setup_screen.dart';
import 'game_style.dart';
import 'games_text.dart';
import 'join_flow.dart';
import 'rooms_live.dart';

/// Extra cards shown below the list of games, each built from the context.
/// Another feature adds its card here (the Hafez fal card goes in this list),
/// so that this file needs no change when it lands.
final List<WidgetBuilder> gamesHomeExtraCards = <WidgetBuilder>[
  // (WidgetBuilder) the Hafez fal card goes here.
];

/// The games of the current group: the open rooms, the games to open, and the
/// locked state when this account may not open a room.
class GamesHomeScreen extends ConsumerWidget {
  const GamesHomeScreen({
    this.onOpenRoom,
    this.onOpenPurchase,
    this.onOpenGift,
    super.key,
  });

  /// Defaults to the room route.
  final void Function(String roomId)? onOpenRoom;

  /// Defaults to the purchase screen.
  final VoidCallback? onOpenPurchase;

  /// Defaults to the gift code screen.
  final VoidCallback? onOpenGift;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
    if (groupId == null) return const Scaffold();
    final home = ref.watch(gamesHomeProvider(groupId));
    final rooms = ref.watch(openRoomsProvider(groupId));

    Future<void> refresh() async {
      ref.invalidate(gamesHomeProvider(groupId));
      ref.invalidate(openRoomsProvider(groupId));
      try {
        await ref.read(gamesHomeProvider(groupId).future);
      } on Object {
        // The screen shows the error.
      }
    }

    return Scaffold(
      appBar: AppBar(title: Text(l10n.gamesTitle)),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: refresh,
          // A short list: a column keeps every card built.
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.all(tokens.pageMargin),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                RoomsLive(groupId: groupId),
                ...home.when(
                  loading: () => const [
                    Center(child: CircularProgressIndicator()),
                  ],
                  error: (error, _) => [
                    Text(
                      l10n.gamesLoadFailed,
                      key: const Key('games-load-failed'),
                      textAlign: TextAlign.center,
                      style: AppTypography.bodyMd,
                    ),
                    TextButton(
                      onPressed: refresh,
                      child: Text(l10n.retryButton),
                    ),
                  ],
                  data: (data) => _content(
                    context,
                    ref,
                    groupId,
                    data,
                    rooms.value ?? const [],
                  ),
                ),
                for (final build in gamesHomeExtraCards) build(context),
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _openRoom(BuildContext context, WidgetRef ref, String roomId) {
    final open = onOpenRoom;
    if (open != null) {
      open(roomId);
    } else {
      context.push(AppRoutes.groupGame(roomId));
    }
  }

  List<Widget> _content(
    BuildContext context,
    WidgetRef ref,
    String groupId,
    GamesHome home,
    List<RoomSummary> rooms,
  ) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return [
      SkinBanner(onFal: () => context.push(AppRoutes.groupFal)),
      SizedBox(height: tokens.spaceSm),
      if (!home.canOpen) ...[
        _LockedCard(
          groupId: groupId,
          onOpenPurchase:
              onOpenPurchase ?? () => context.push(AppRoutes.profileBilling),
          onOpenGift: onOpenGift ?? () => context.push(AppRoutes.groupGift),
        ),
        SizedBox(height: tokens.spaceMd),
      ],
      // The open rooms come first: joining one is what most visits are for.
      if (rooms.isEmpty)
        Text(
          l10n.gamesNoRooms,
          key: const Key('games-no-rooms'),
          style: AppTypography.bodyMd,
        )
      else ...[
        Text(l10n.gamesRunningTitle, style: AppTypography.titleMd),
        SizedBox(height: tokens.spaceSm),
        for (final room in _invitedFirst(rooms))
          _RoomCard(
            room: room,
            onTap: () => _enterRoom(context, ref, groupId, room),
            onNew: _newRoomAction(context, ref, groupId, home, room),
          ),
      ],
      SizedBox(height: tokens.spaceLg),
      _grid(context, ref, groupId, home),
      SizedBox(height: tokens.spaceMd),
    ];
  }

  /// Rooms the account is invited to first; the order of the server stays.
  List<RoomSummary> _invitedFirst(List<RoomSummary> rooms) => [
    for (final r in rooms)
      if (r.invited && !r.joined) r,
    for (final r in rooms)
      if (!(r.invited && !r.joined)) r,
  ];

  GameInfo? _info(GamesHome home, String game) {
    for (final g in home.games) {
      if (g.game == game) return g;
    }
    return null;
  }

  /// The «new room» button of a room card; null when the account cannot open
  /// a room of that game.
  VoidCallback? _newRoomAction(
    BuildContext context,
    WidgetRef ref,
    String groupId,
    GamesHome home,
    RoomSummary room,
  ) {
    final info = _info(home, room.game);
    if (!room.known || info == null || !info.known || !home.canOpen) {
      return null;
    }
    return () => _open(
      context,
      ref,
      groupId,
      home,
      info,
      mode: room.game == GameIds.chance ? room.mode : null,
    );
  }

  /// The open room of [game] (and, for chance, of [mode]) the tap on a tile
  /// leads to: the one this account is in, else one it is invited to.
  RoomSummary? _existingRoom(
    List<RoomSummary> rooms,
    String game,
    String? mode,
  ) {
    final same = [
      for (final r in rooms)
        if (r.known &&
            r.game == game &&
            r.status != RoomStatus.finished &&
            (game != GameIds.chance || (r.mode ?? ChanceView.chore) == mode))
          r,
    ];
    if (same.isEmpty) return null;
    return same.firstWhere(
      (r) => r.joined,
      orElse: () => same.firstWhere((r) => r.invited, orElse: () => same.first),
    );
  }

  /// Opens a room of the list; a room the account is not in is joined first
  /// with the people of this phone.
  Future<void> _enterRoom(
    BuildContext context,
    WidgetRef ref,
    String groupId,
    RoomSummary room,
  ) async {
    final l10n = AppLocalizations.of(context);
    if (!room.known) {
      showMessage(context, l10n.gamesUpdateApp);
      return;
    }
    if (!room.joined) {
      final repo = ref.read(gamesRepositoryProvider);
      final outcome = await joinWithAgeCheck(
        context,
        ref,
        groupId: groupId,
        adultRoom: isAdultRoom(room.level),
        join: (ids) async {
          try {
            await repo.join(groupId, room.id, playerIds: ids);
            return null;
          } on GamesException catch (e) {
            return e;
          }
        },
      );
      if (!context.mounted || outcome.cancelled) return;
      final error = outcome.error;
      if (error != null) {
        showMessage(context, gamesErrorText(l10n, error));
        ref.invalidate(openRoomsProvider(groupId));
        return;
      }
      ref.invalidate(openRoomsProvider(groupId));
    }
    if (context.mounted) _openRoom(context, ref, room.id);
  }

  /// A tap on a tile: an open room of the same game leads into that room;
  /// only when there is none the setup page opens, so that a second room is
  /// never made by accident.
  Future<void> _tileTap(
    BuildContext context,
    WidgetRef ref,
    String groupId,
    GamesHome home,
    GameInfo info, {
    String? mode,
  }) async {
    final l10n = AppLocalizations.of(context);
    if (!info.known) {
      showMessage(context, l10n.gamesUpdateApp);
      return;
    }
    List<RoomSummary> rooms;
    try {
      // The list may still be on its way: wait for it rather than guess.
      rooms = await ref.read(openRoomsProvider(groupId).future);
    } on Object {
      if (context.mounted) showMessage(context, l10n.gamesLoadFailed);
      return;
    }
    if (!context.mounted) return;
    final existing = _existingRoom(rooms, info.game, mode);
    if (existing != null) {
      await _enterRoom(context, ref, groupId, existing);
      return;
    }
    await _open(context, ref, groupId, home, info, mode: mode);
  }

  /// The grid: the fal first, then the games and the chance modes.
  Widget _grid(
    BuildContext context,
    WidgetRef ref,
    String groupId,
    GamesHome home,
  ) {
    final l10n = AppLocalizations.of(context);
    GameInfo? find(String game) {
      for (final g in home.games) {
        if (g.game == game) return g;
      }
      return null;
    }

    final tiles = <Widget>[
      _GameTile(
        key: const Key('game-fal'),
        label: l10n.falTitle,
        tile: GameTiles.fal,
        onTap: () => context.push(AppRoutes.groupFal),
      ),
      // The adult fal: the badge is always there; the server says if it opens.
      _GameTile(
        key: const Key('game-fal-iraj'),
        label: l10n.falIrajTileLabel,
        tile: GameTiles.irajFal,
        locked: true,
        showLock: home.falIraj != FalIrajState.open,
        onTap: () => openIrajFal(context, home.falIraj),
        badgeAction: () => openIrajFal(context, home.falIraj),
        badgeKey: const Key('fal-iraj-tile-badge'),
      ),
    ];
    for (final game in [
      GameIds.truthDare,
      GameIds.pantomime,
      GameIds.esmFamil,
    ]) {
      final info = find(game);
      if (info == null) continue;
      tiles.add(
        _GameTile(
          key: Key('game-$game'),
          label: gameName(l10n, game),
          tile: GameTiles.of(game),
          locked: info.adultLocked,
          onTap: () => _tileTap(context, ref, groupId, home, info),
          onLongPress: () => _open(context, ref, groupId, home, info),
        ),
      );
    }
    final chance = find(GameIds.chance);
    if (chance != null) {
      for (final mode in [
        ChanceView.dice,
        ChanceView.wheel,
        ChanceView.qahvechi,
        ChanceView.chore,
      ]) {
        tiles.add(
          _GameTile(
            key: Key('game-chance-$mode'),
            label: GameTiles.titleOf(l10n, GameIds.chance, null, mode),
            tile: GameTiles.of(GameIds.chance, mode: mode),
            locked: chance.adultLocked,
            onTap: () =>
                _tileTap(context, ref, groupId, home, chance, mode: mode),
            onLongPress: () =>
                _open(context, ref, groupId, home, chance, mode: mode),
          ),
        );
      }
    }
    for (final info in home.games) {
      if (info.known) continue;
      tiles.add(
        _GameTile(
          key: Key('game-${info.game}'),
          label: l10n.gamesNameUnknown,
          tile: info.game,
          onTap: () => showMessage(context, l10n.gamesUpdateApp),
        ),
      );
    }
    return GridView.count(
      key: const Key('games-grid'),
      crossAxisCount: 2,
      mainAxisSpacing: 12,
      crossAxisSpacing: 12,
      shrinkWrap: true,
      physics: const NeverScrollableScrollPhysics(),
      children: tiles,
    );
  }

  Future<void> _open(
    BuildContext context,
    WidgetRef ref,
    String groupId,
    GamesHome home,
    GameInfo info, {
    String? mode,
  }) async {
    final l10n = AppLocalizations.of(context);
    if (!info.known) {
      showMessage(context, l10n.gamesUpdateApp);
      return;
    }
    if (!home.canOpen) {
      showMessage(context, l10n.gamesLockedTitle);
      return;
    }
    final request = await Navigator.of(context).push<OpenRoomRequest>(
      // The explicit «new room» path: the setup page is shown on purpose.
      MaterialPageRoute(
        builder: (_) => GameSetupScreen(
          info: info,
          groupId: groupId,
          homeRules: home.levelRules,
          adultConfirmed: !home.needsAdultConfirmation,
          mode: mode,
        ),
      ),
    );
    if (request == null || !context.mounted) return;
    final repo = ref.read(gamesRepositoryProvider);
    // An adult room of an account that has not confirmed its age: the sheet
    // comes once, then the room is opened once more.
    var asked = false;
    while (true) {
      try {
        var room = await repo.open(
          groupId,
          game: info.game,
          level: request.level,
          options: request.options,
          name: request.name,
          invitePersonIds: request.invitePersonIds,
        );
        ref.invalidate(openRoomsProvider(groupId));
        try {
          // Owner 2026-12-17: the room always opens in the lobby, so other phones can join
          // before the host starts.
          room = await _fillRoom(repo, groupId, room, request);
        } on GamesException catch (e) {
          // The room exists: its lobby is where the rest is settled.
          if (context.mounted) {
            showMessage(
              context,
              e.code == GamesErrors.levelNotAllowed &&
                      request.level == Levels.adult
                  ? l10n.gamesErrorAdultLobby
                  : gamesErrorText(l10n, e),
            );
          }
        }
        if (context.mounted) _openRoom(context, ref, room.id);
        return;
      } on GamesException catch (e) {
        if (!context.mounted) return;
        if (e.code == GamesErrors.adultConfirmationRequired && !asked) {
          asked = true;
          if (await confirmAdultAge(context) && context.mounted) continue;
          return;
        }
        if (e.code == GamesErrors.gamesLocked) {
          ref.invalidate(gamesHomeProvider(groupId));
        }
        showMessage(context, gamesErrorText(l10n, e));
        return;
      }
    }
  }

  /// Puts the chosen people and the guests of the setup page in the room.
  Future<Room> _fillRoom(
    GamesRepository repo,
    String groupId,
    Room room,
    OpenRoomRequest request,
  ) async {
    var current = room;
    final inRoom = {for (final p in current.mine) p.id};
    final join = [
      for (final id in request.personIds)
        if (!inRoom.contains(id)) id,
    ];
    if (join.isNotEmpty) {
      current = await repo.join(groupId, current.id, playerIds: join);
    }
    for (final g in request.guests) {
      current = await repo.addGuest(
        groupId,
        current.id,
        name: g.name,
        band: g.band,
      );
    }
    return current;
  }
}

/// A square picture tile: no text, a label for screen readers, and the «+۱۸»
/// badge for a game whose adult level is locked.
class _GameTile extends StatelessWidget {
  const _GameTile({
    required this.label,
    required this.tile,
    required this.onTap,
    this.onLongPress,
    this.locked = false,
    this.showLock = true,
    this.badgeAction,
    this.badgeKey = const Key('adult-badge'),
    super.key,
  });

  /// The key of the badge; the adult fal has its own, so that the badges of
  /// the games can be told apart from it.
  final Key badgeKey;

  final String label;
  final String tile;
  final VoidCallback onTap;

  /// A long press opens the setup page even when a room of the game exists.
  final VoidCallback? onLongPress;

  /// Whether the «+۱۸» badge shows.
  final bool locked;

  /// Whether the badge carries a lock (the adult level cannot be opened).
  final bool showLock;

  /// What a tap on the badge does; the "coming soon" message by default.
  final VoidCallback? badgeAction;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Stack(
      children: [
        Positioned.fill(
          child: Semantics(
            label: label,
            button: true,
            excludeSemantics: true,
            onTap: onTap,
            onLongPress: onLongPress,
            child: Material(
              color: Colors.transparent,
              borderRadius: BorderRadius.circular(20),
              clipBehavior: Clip.antiAlias,
              child: InkWell(
                onTap: onTap,
                onLongPress: onLongPress,
                child: TileImage(tile),
              ),
            ),
          ),
        ),
        if (locked)
          PositionedDirectional(
            top: 6,
            start: 6,
            child: Semantics(
              label: showLock
                  ? '${l10n.gamesAdultBadge} ${l10n.gamesTileSoon}'
                  : l10n.gamesAdultBadge,
              button: true,
              excludeSemantics: true,
              child: GestureDetector(
                key: badgeKey,
                behavior: HitTestBehavior.opaque,
                onTap:
                    badgeAction ??
                    () => showMessage(context, l10n.gamesTileSoon),
                child: Padding(
                  padding: const EdgeInsets.all(6),
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 4,
                    ),
                    decoration: BoxDecoration(
                      color: const Color(0xCC1E1410),
                      borderRadius: BorderRadius.circular(14),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          l10n.gamesAdultBadge,
                          style: AppTypography.labelLg.copyWith(
                            color: Colors.white,
                            fontSize: 12,
                          ),
                        ),
                        if (showLock) ...[
                          const SizedBox(width: 4),
                          const Icon(
                            Icons.lock_outline,
                            size: 13,
                            color: Colors.white,
                          ),
                        ],
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
      ],
    );
  }
}

/// An open room: the picture of its game, its title, the host and the number
/// of players, a clear «join» (or «continue») button and, when the account
/// may open rooms, «new room».
class _RoomCard extends StatelessWidget {
  const _RoomCard({required this.room, required this.onTap, this.onNew});

  final RoomSummary room;
  final VoidCallback onTap;

  /// Opens the setup page of the same game; null hides the button.
  final VoidCallback? onNew;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final invited = room.invited && !room.joined;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Material(
        color: scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(24),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          key: Key('room-${room.id}'),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    ClipRRect(
                      borderRadius: BorderRadius.circular(14),
                      child: SizedBox.square(
                        key: Key('room-tile-${room.id}'),
                        dimension: 56,
                        child: TileImage(
                          GameTiles.of(room.game, mode: room.mode),
                        ),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          if (invited)
                            Padding(
                              padding: const EdgeInsets.only(bottom: 4),
                              child: Container(
                                key: Key('room-invited-${room.id}'),
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 10,
                                  vertical: 2,
                                ),
                                decoration: BoxDecoration(
                                  color: scheme.tertiaryContainer,
                                  borderRadius: BorderRadius.circular(12),
                                ),
                                child: Text(
                                  l10n.uxGamesInvitedBadge,
                                  style: AppTypography.labelLg.copyWith(
                                    color: scheme.onTertiaryContainer,
                                  ),
                                ),
                              ),
                            ),
                          Text(
                            roomSummaryTitle(l10n, room),
                            key: Key('room-title-${room.id}'),
                            style: AppTypography.titleMd,
                          ),
                          Text(
                            room.known
                                ? [
                                    // The title already has the host unless
                                    // the host named the room.
                                    if (room.name != null) room.hostName,
                                    levelName(l10n, room.level),
                                    l10n.gamesRoomPlayers(room.playerCount),
                                    statusName(l10n, room.status),
                                  ].where((s) => s.isNotEmpty).join(' • ')
                                : l10n.gamesUpdateApp,
                            style: AppTypography.bodySm,
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Wrap(
                  alignment: WrapAlignment.spaceBetween,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: 8,
                  runSpacing: 4,
                  children: [
                    if (onNew != null)
                      OutlinedButton(
                        key: Key('room-new-${room.id}'),
                        onPressed: onNew,
                        child: Text(l10n.uxGamesNewRoom),
                      ),
                    FilledButton(
                      key: Key(
                        room.joined
                            ? 'room-continue-${room.id}'
                            : 'room-join-${room.id}',
                      ),
                      style: FilledButton.styleFrom(
                        backgroundColor: GameColors.brown,
                        shape: const StadiumBorder(),
                        minimumSize: const Size(96, 44),
                      ),
                      onPressed: onTap,
                      child: Text(
                        room.joined ? l10n.gamesContinue : l10n.uxGamesJoin,
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Shown when this account may not open a room. Joining stays possible.
class _LockedCard extends ConsumerWidget {
  const _LockedCard({
    required this.groupId,
    required this.onOpenPurchase,
    required this.onOpenGift,
  });

  final String groupId;
  final VoidCallback onOpenPurchase;
  final VoidCallback onOpenGift;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final supported = ref.watch(billingClientProvider).supported;
    final giftEntry = ref.watch(giftEntryProvider(groupId));
    return Container(
      key: const Key('games-locked'),
      padding: EdgeInsets.all(tokens.spaceMd),
      decoration: BoxDecoration(
        color: scheme.secondaryContainer,
        borderRadius: BorderRadius.circular(tokens.radiusMd),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                Icons.lock_outline,
                size: 18,
                color: scheme.onSecondaryContainer,
              ),
              SizedBox(width: tokens.spaceSm),
              Expanded(
                child: Text(
                  l10n.gamesLockedTitle,
                  style: AppTypography.labelLg.copyWith(
                    color: scheme.onSecondaryContainer,
                  ),
                ),
              ),
            ],
          ),
          SizedBox(height: tokens.spaceSm),
          Text(
            l10n.gamesLockedBody,
            style: AppTypography.bodyMd.copyWith(
              color: scheme.onSecondaryContainer,
            ),
          ),
          if (supported) ...[
            SizedBox(height: tokens.spaceSm),
            FilledButton(
              key: const Key('games-unlock'),
              onPressed: onOpenPurchase,
              child: Text(l10n.chatGateUnlock),
            ),
          ],
          if (giftEntry) ...[
            SizedBox(height: tokens.spaceSm),
            OutlinedButton.icon(
              key: const Key('games-gift'),
              onPressed: onOpenGift,
              icon: const Icon(AppIcons.gift),
              label: Text(l10n.giftCodeAction),
            ),
          ],
        ],
      ),
    );
  }
}
