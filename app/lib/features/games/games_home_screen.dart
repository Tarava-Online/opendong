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
import '../groups/group_widgets.dart';
import '../profile/profile_widgets.dart';
import 'games_text.dart';
import 'open_room_sheet.dart';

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
      if (!home.canOpen) ...[
        _LockedCard(
          groupId: groupId,
          onOpenPurchase:
              onOpenPurchase ?? () => context.push(AppRoutes.profileBilling),
          onOpenGift: onOpenGift ?? () => context.push(AppRoutes.groupGift),
        ),
        SizedBox(height: tokens.spaceMd),
      ],
      Text(l10n.gamesOpenRooms, style: AppTypography.titleMd),
      SizedBox(height: tokens.spaceSm),
      if (rooms.isEmpty)
        Text(
          l10n.gamesNoRooms,
          key: const Key('games-no-rooms'),
          style: AppTypography.bodyMd,
        ),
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
      SizedBox(height: tokens.spaceLg),
      Text(l10n.gamesChooseGame, style: AppTypography.titleMd),
      SizedBox(height: tokens.spaceSm),
      for (final info in home.games)
        _GameCard(
          info: info,
          onTap: () => _open(context, ref, groupId, home, info),
        ),
      SizedBox(height: tokens.spaceMd),
    ];
  }

  Future<void> _open(
    BuildContext context,
    WidgetRef ref,
    String groupId,
    GamesHome home,
    GameInfo info,
  ) async {
    final l10n = AppLocalizations.of(context);
    if (!info.known) {
      showMessage(context, l10n.gamesUpdateApp);
      return;
    }
    if (!home.canOpen) {
      showMessage(context, l10n.gamesLockedTitle);
      return;
    }
    final request = await showOpenRoomSheet(context, info);
    if (request == null || !context.mounted) return;
    try {
      final room = await ref
          .read(gamesRepositoryProvider)
          .open(
            groupId,
            game: info.game,
            level: request.level,
            options: request.options,
          );
      ref.invalidate(openRoomsProvider(groupId));
      if (context.mounted) _openRoom(context, ref, room.id);
    } on GamesException catch (e) {
      if (!context.mounted) return;
      if (e.code == GamesErrors.gamesLocked) {
        ref.invalidate(gamesHomeProvider(groupId));
      }
      showMessage(context, gamesErrorText(l10n, e));
    }
  }
}

class _RoomCard extends StatelessWidget {
  const _RoomCard({required this.room, required this.onTap});

  final RoomSummary room;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Card(
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        key: Key('room-${room.id}'),
        minVerticalPadding: 12,
        title: Text(
          room.known ? gameName(l10n, room.game) : l10n.gamesNameUnknown,
        ),
        subtitle: Text(
          room.known
              ? [
                  levelName(l10n, room.level),
                  l10n.gamesRoomPlayers(room.playerCount),
                  statusName(l10n, room.status),
                ].where((s) => s.isNotEmpty).join(' • ')
              : l10n.gamesUpdateApp,
        ),
        trailing: room.joined ? Pill(label: l10n.gamesRoomJoined) : null,
        onTap: onTap,
      ),
    );
  }
}

class _GameCard extends StatelessWidget {
  const _GameCard({required this.info, required this.onTap});

  final GameInfo info;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Card(
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        key: Key('game-${info.game}'),
        minVerticalPadding: 12,
        enabled: info.known,
        title: Text(gameName(l10n, info.game)),
        subtitle: Text(
          info.known
              ? '${gameBlurb(l10n, info.game)}\n'
                    '${l10n.gamesPlayersRange(info.minPlayers, info.maxPlayers)}'
              : l10n.gamesUpdateApp,
        ),
        isThreeLine: info.known,
        trailing: Icon(
          AppIcons.chevron,
          color: info.known ? scheme.onSurfaceVariant : scheme.outline,
        ),
        onTap: info.known ? onTap : null,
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
