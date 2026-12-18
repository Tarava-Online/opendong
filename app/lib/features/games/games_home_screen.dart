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
      _grid(context, ref, groupId, home),
      SizedBox(height: tokens.spaceLg),
      if (rooms.isEmpty)
        Text(
          l10n.gamesNoRooms,
          key: const Key('games-no-rooms'),
          style: AppTypography.bodyMd,
        )
      else ...[
        Text(l10n.gamesRunningTitle, style: AppTypography.titleMd),
        SizedBox(height: tokens.spaceSm),
        for (final room in rooms)
          _RoomCard(
            room: room,
            onTap: () async {
              if (!room.known) {
                showMessage(context, l10n.gamesUpdateApp);
                return;
              }
              _openRoom(context, ref, room.id);
            },
          ),
      ],
      SizedBox(height: tokens.spaceMd),
    ];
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
          onTap: () => _open(context, ref, groupId, home, info),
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
            onTap: () => _open(context, ref, groupId, home, chance, mode: mode),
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
            child: Material(
              color: Colors.transparent,
              borderRadius: BorderRadius.circular(20),
              clipBehavior: Clip.antiAlias,
              child: InkWell(
                onTap: onTap,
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

/// A running room: game, level and players, and the «continue» pill.
class _RoomCard extends StatelessWidget {
  const _RoomCard({required this.room, required this.onTap});

  final RoomSummary room;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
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
            child: Row(
              children: [
                Container(
                  width: 48,
                  height: 48,
                  decoration: BoxDecoration(
                    color: GameColors.peach,
                    borderRadius: BorderRadius.circular(14),
                  ),
                  child: const Icon(Icons.bolt, color: GameColors.brown),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        room.known
                            ? GameTiles.titleOf(
                                l10n,
                                room.game,
                                null,
                                room.mode,
                              )
                            : l10n.gamesNameUnknown,
                        style: AppTypography.titleMd,
                      ),
                      Text(
                        room.known
                            ? [
                                levelName(l10n, room.level),
                                l10n.gamesRoomPlayers(room.playerCount),
                                statusName(l10n, room.status),
                              ].where((s) => s.isNotEmpty).join(' • ')
                            : l10n.gamesUpdateApp,
                        style: AppTypography.bodySm,
                      ),
                      const SizedBox(height: 6),
                      Row(
                        children: [
                          for (var i = 0; i < room.playerCount && i < 5; i++)
                            Padding(
                              padding: const EdgeInsetsDirectional.only(end: 4),
                              child: CircleAvatar(
                                radius: 12,
                                backgroundColor: scheme.primaryContainer,
                                child: Icon(
                                  Icons.person,
                                  size: 14,
                                  color: scheme.onPrimaryContainer,
                                ),
                              ),
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 18,
                    vertical: 10,
                  ),
                  decoration: BoxDecoration(
                    color: GameColors.brown,
                    borderRadius: BorderRadius.circular(24),
                  ),
                  child: Text(
                    l10n.gamesContinue,
                    style: AppTypography.labelLg.copyWith(color: Colors.white),
                  ),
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
