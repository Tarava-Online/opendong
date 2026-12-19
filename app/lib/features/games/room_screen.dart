import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../games/game_models.dart';
import '../../games/games_providers.dart';
import '../../games/room_controller.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../profile/profile_widgets.dart';
import 'chance_screen.dart';
import 'end_screen.dart';
import 'esm_famil_screen.dart';
import 'game_style.dart';
import 'game_widgets.dart';
import 'games_text.dart';
import 'join_bar.dart';
import 'lobby_screen.dart';
import 'pantomime_screen.dart';
import 'truth_dare_screen.dart';

/// One room: the lobby, the game of its current phase, or the end. It polls
/// the server while it is in front and the app is in the foreground.
class RoomScreen extends ConsumerStatefulWidget {
  const RoomScreen({required this.roomId, super.key});

  final String roomId;

  @override
  ConsumerState<RoomScreen> createState() => _RoomScreenState();
}

class _RoomScreenState extends ConsumerState<RoomScreen>
    with WidgetsBindingObserver {
  late final String _groupId;
  late final RoomController _controller;

  /// The server took this phone into a game that has no late join: it plays
  /// from the next round.
  bool _joinedForNextRound = false;

  @override
  void initState() {
    super.initState();
    // The route is only open while there is a current group.
    _groupId = ref.read(currentGroupProvider)!.id;
    _controller = RoomController(
      repository: ref.read(gamesRepositoryProvider),
      groupId: _groupId,
      roomId: widget.roomId,
    )..start();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    switch (state) {
      case AppLifecycleState.resumed:
        _controller.start();
      case AppLifecycleState.paused ||
          AppLifecycleState.hidden ||
          AppLifecycleState.detached:
        _controller.stop();
      case AppLifecycleState.inactive:
        break;
    }
  }

  void _back() => Navigator.of(context).maybePop();

  Future<void> _leave() async {
    final l10n = AppLocalizations.of(context);
    final error = await _controller.leave();
    if (!mounted) return;
    if (error != null) {
      showMessage(context, gamesErrorText(l10n, error));
      return;
    }
    _back();
  }

  Future<void> _close() async {
    final l10n = AppLocalizations.of(context);
    final yes = await confirmDialog(
      context,
      title: l10n.gamesCloseQuestion,
      confirmLabel: l10n.gamesCloseRoom,
    );
    if (!yes || !mounted) return;
    final error = await _controller.closeRoom();
    if (!mounted) return;
    if (error != null) {
      showMessage(context, gamesErrorText(l10n, error));
      return;
    }
    _back();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: _controller,
      builder: (context, _) {
        final l10n = AppLocalizations.of(context);
        final state = _controller.state;
        final room = state.room;
        return Scaffold(
          appBar: AppBar(
            title: Text(
              room == null ? l10n.gamesTitle : roomTitle(l10n, room),
            ),
            actions: [
              if (room != null && !state.gone)
                PopupMenuButton<_RoomMenu>(
                  key: const Key('room-menu'),
                  icon: const Icon(AppIcons.more),
                  onSelected: (item) => switch (item) {
                    _RoomMenu.leave => _leave(),
                    _RoomMenu.close => _close(),
                  },
                  itemBuilder: (context) => [
                    PopupMenuItem(
                      value: _RoomMenu.leave,
                      child: Text(l10n.gamesLeaveRoom),
                    ),
                    if (room.isHost)
                      PopupMenuItem(
                        value: _RoomMenu.close,
                        child: Text(l10n.gamesCloseRoom),
                      ),
                  ],
                ),
            ],
          ),
          body: Column(
            children: [
              if (state.offline && !state.gone) const _OfflineStrip(),
              Expanded(child: _body(context, state)),
            ],
          ),
        );
      },
    );
  }

  Widget _body(BuildContext context, RoomState state) {
    final l10n = AppLocalizations.of(context);
    final room = state.room;
    if (state.gone) {
      return _Notice(
        text: l10n.gamesRoomGone,
        keyName: 'room-gone',
        onBack: _back,
      );
    }
    if (room == null) return const Center(child: CircularProgressIndicator());
    if (!room.knownGame) {
      return _Notice(
        text: l10n.gamesUpdateApp,
        keyName: 'room-update',
        onBack: _back,
      );
    }
    // The note belongs to the game that runs now.
    if (room.status != RoomStatus.playing) _joinedForNextRound = false;
    switch (room.status) {
      case RoomStatus.lobby:
        return LobbyView(
          room: room,
          controller: _controller,
          groupId: _groupId,
        );
      case RoomStatus.finished:
        return EndView(room: room, controller: _controller, onBack: _back);
      case RoomStatus.playing:
        if (room.view?.phase == 'finished') {
          return EndView(room: room, controller: _controller, onBack: _back);
        }
        if (showJoinBar(room, accepted: _joinedForNextRound)) {
          return Column(
            children: [
              JoinBar(
                room: room,
                controller: _controller,
                groupId: _groupId,
                accepted: _joinedForNextRound,
                onAccepted: () => setState(() => _joinedForNextRound = true),
              ),
              Expanded(child: _game(room)),
            ],
          );
        }
        return _game(room);
      default:
        return const GamePage(children: [WaitingCard()]);
    }
  }

  Widget _game(Room room) => switch (room.game) {
    GameIds.pantomime => PantomimeScreen(room: room, controller: _controller),
    GameIds.truthDare => TruthDareScreen(room: room, controller: _controller),
    GameIds.esmFamil => EsmFamilScreen(room: room, controller: _controller),
    GameIds.chance => ChanceScreen(room: room, controller: _controller),
    _ => const GamePage(children: [WaitingCard()]),
  };
}

enum _RoomMenu { leave, close }

class _OfflineStrip extends StatelessWidget {
  const _OfflineStrip();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      key: const Key('room-offline'),
      width: double.infinity,
      color: scheme.errorContainer,
      padding: EdgeInsets.all(tokens.spaceSm),
      child: Text(
        l10n.gamesOffline,
        textAlign: TextAlign.center,
        style: AppTypography.bodySm.copyWith(color: scheme.onErrorContainer),
      ),
    );
  }
}

class _Notice extends StatelessWidget {
  const _Notice({
    required this.text,
    required this.keyName,
    required this.onBack,
  });

  final String text;
  final String keyName;
  final VoidCallback onBack;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return GamePage(
      children: [
        const SizedBox(height: 48),
        Text(
          text,
          key: Key(keyName),
          textAlign: TextAlign.center,
          style: AppTypography.titleMd,
        ),
        const SizedBox(height: 24),
        BigButton(
          key: const Key('room-back'),
          label: l10n.gamesBackToGames,
          onPressed: onBack,
        ),
      ],
    );
  }
}
