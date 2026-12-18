import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// The colours of the games screens (the mockups of the games tab).
abstract final class GameColors {
  static const emerald = Color(0xFF1B6B4A);
  static const mint = Color(0xFFA0F0C8);
  static const orange = Color(0xFFF26A1B);
  static const peach = Color(0xFFFFDCCB);
  static const brown = Color(0xFF42281E);
  static const danger = Color(0xFFB3261E);
}

/// The names of the tiles in `assets/games/tiles`.
abstract final class GameTiles {
  static const fal = 'fal';
  static const irajFal = 'iraj_fal';
  static const truthDare = 'truth_dare';
  static const pantomime = 'pantomime';
  static const esmFamil = 'esm_famil';
  static const dice = 'dice';
  static const wheel = 'wheel';
  static const qahvechi = 'qahvechi';
  static const chore = 'chore';

  /// The tile of a game; the chance game uses the tile of its [mode].
  static String of(String game, {String? mode}) => switch (game) {
    GameIds.truthDare => truthDare,
    GameIds.pantomime => pantomime,
    GameIds.esmFamil => esmFamil,
    GameIds.chance => switch (mode) {
      ChanceView.dice => dice,
      ChanceView.wheel => wheel,
      ChanceView.qahvechi => qahvechi,
      _ => chore,
    },
    _ => game,
  };

  /// The mode of a chance game from its [options] (`{mode}`), or null.
  static String? modeOf(Map<String, Object?>? options) {
    final mode = options?['mode'];
    return mode is String ? mode : null;
  }

  /// The name users see for a game. Every chance mode is a game of its own:
  /// the name of the mode, never an umbrella name. [options] is the room's
  /// (or the setup's) `{mode}`; [mode] wins when both are given.
  static String titleOf(
    AppLocalizations l10n,
    String game, [
    Map<String, Object?>? options,
    String? mode,
  ]) {
    if (game != GameIds.chance) return gameName(l10n, game);
    return switch (mode ?? modeOf(options)) {
      ChanceView.dice => l10n.gamesModeDice,
      ChanceView.wheel => l10n.gamesModeWheel,
      ChanceView.qahvechi => l10n.gamesModeQahvechi,
      ChanceView.chore => l10n.gamesModeChore,
      _ => gameName(l10n, game),
    };
  }

  /// The rule line of a game; a chance game gives the line of its mode.
  static String ruleOf(
    AppLocalizations l10n,
    String game, [
    Map<String, Object?>? options,
    String? mode,
  ]) {
    if (game != GameIds.chance) return gameBlurb(l10n, game);
    return switch (mode ?? modeOf(options)) {
      ChanceView.dice => l10n.gamesModeDiceHint,
      ChanceView.wheel => l10n.gamesModeWheelHint,
      ChanceView.qahvechi => l10n.gamesModeQahvechiHint,
      ChanceView.chore => l10n.gamesModeChoreHint,
      _ => gameBlurb(l10n, game),
    };
  }
}

/// The mode of a chance [room]: its view's, else its options'.
String? roomMode(Room room) {
  final view = room.view;
  if (view is ChanceView && view.mode.isNotEmpty) return view.mode;
  return GameTiles.modeOf(room.options);
}

/// The name of the game of [room], as users see it.
String roomTitle(AppLocalizations l10n, Room room) =>
    GameTiles.titleOf(l10n, room.game, room.options, roomMode(room));

/// A tile picture. A missing file shows a plain colour instead of failing.
class TileImage extends StatelessWidget {
  const TileImage(this.name, {this.fit = BoxFit.cover, super.key});

  final String name;
  final BoxFit fit;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Image.asset(
      'assets/games/tiles/$name.webp',
      fit: fit,
      excludeFromSemantics: true,
      errorBuilder: (_, _, _) => ColoredBox(color: scheme.surfaceContainerHigh),
    );
  }
}

/// A soft, blurred, low-opacity picture of the game behind [child].
class GameBackdrop extends StatelessWidget {
  const GameBackdrop({required this.tile, required this.child, super.key});

  final String tile;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Stack(
      children: [
        Positioned.fill(
          child: ExcludeSemantics(
            child: Opacity(
              opacity: 0.14,
              child: ImageFiltered(
                imageFilter: ui.ImageFilter.blur(sigmaX: 14, sigmaY: 14),
                child: TileImage(tile),
              ),
            ),
          ),
        ),
        child,
      ],
    );
  }
}

/// What every game screen is built in: the picture of the game softly behind,
/// the shared [GameHeader], and the scrolling [children] of the phase.
class GameShell extends StatelessWidget {
  const GameShell({
    required this.room,
    required this.controller,
    required this.children,
    super.key,
  });

  final Room room;
  final RoomController controller;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return GameBackdrop(
      tile: GameTiles.of(room.game, mode: roomMode(room)),
      child: Column(
        children: [
          GameHeader(room: room, controller: controller),
          Expanded(child: GamePage(children: children)),
        ],
      ),
    );
  }
}

/// A round avatar with the first letter of the name.
class PlayerDot extends StatelessWidget {
  const PlayerDot({required this.name, this.radius = 20, this.ring, super.key});

  final String name;
  final double radius;
  final Color? ring;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final letter = name.isEmpty ? '' : String.fromCharCode(name.runes.first);
    return ExcludeSemantics(
      child: Container(
        padding: const EdgeInsets.all(2),
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          border: ring == null ? null : Border.all(color: ring!, width: 3),
        ),
        child: CircleAvatar(
          radius: radius,
          backgroundColor: scheme.primaryContainer,
          child: Text(
            letter,
            style: AppTypography.titleMd.copyWith(
              color: scheme.onPrimaryContainer,
              fontSize: radius * 0.9,
            ),
          ),
        ),
      ),
    );
  }
}

/// The header that every game screen shares: the round and a segmented bar,
/// done and left, the countdown ring, and the players with their scores.
class GameHeader extends StatelessWidget {
  const GameHeader({required this.room, required this.controller, super.key});

  final Room room;
  final RoomController controller;

  /// The player whose turn it is, if the game has one.
  String? get _currentId => switch (room.view) {
    TruthDareView(:final playerId) => playerId,
    PantomimeView(:final actorId) => actorId,
    ChanceView(:final nextId) => nextId,
    _ => null,
  };

  @override
  Widget build(BuildContext context) {
    final view = room.view;
    if (view == null) return const SizedBox.shrink();
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final progress = view.progress;
    var round = progress?.round;
    var rounds = progress?.rounds;
    if (view is PantomimeView) {
      round ??= view.round;
      rounds ??= view.rounds;
    } else if (view is EsmFamilView) {
      round ??= view.round;
      rounds ??= view.rounds;
    }
    final done = progress?.turnsDone;
    final left = progress?.turnsLeft;
    final deadline = progress?.deadline;
    final players = [
      for (final p in room.players)
        if (!p.left) p,
    ];
    final current = room.player(_currentId);
    final passTotal = room.intOption('passes', 2);
    return Padding(
      key: const Key('game-header'),
      padding: EdgeInsets.fromLTRB(
        tokens.pageMargin,
        tokens.spaceSm,
        tokens.pageMargin,
        tokens.spaceSm,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (round != null)
                      Text(
                        rounds == null
                            ? l10n.gamesHdrRoundN(round)
                            : l10n.gamesRoundOf(round, rounds),
                        key: const Key('header-round'),
                        style: AppTypography.titleMd,
                      ),
                    if (done != null || left != null)
                      Text(
                        [
                          if (done != null) l10n.gamesHdrDone(done),
                          if (left != null) l10n.gamesHdrLeft(left),
                        ].join(' · '),
                        key: const Key('header-turns'),
                        style: AppTypography.bodySm.copyWith(
                          color: scheme.onSurfaceVariant,
                        ),
                      ),
                  ],
                ),
              ),
              if (deadline != null)
                CountdownRing(
                  controller: controller,
                  deadline: deadline,
                  totalMs: _totalMs(),
                ),
            ],
          ),
          if (round != null && rounds != null && rounds > 0) ...[
            SizedBox(height: tokens.spaceSm),
            SegmentBar(round: round, rounds: rounds),
          ],
          if (players.isNotEmpty) ...[
            SizedBox(height: tokens.spaceMd),
            // The strip is a picture of the players: its text keeps its size.
            MediaQuery.withNoTextScaling(
              child: SizedBox(
                height: 96,
                child: ListView(
                key: const Key('header-players'),
                scrollDirection: Axis.horizontal,
                children: [
                  for (final p in players)
                    _PlayerChip(player: p, current: p.id == current?.id),
                  if (view is TruthDareView)
                    Padding(
                      padding: const EdgeInsetsDirectional.only(start: 8),
                      child: Center(
                        child: Container(
                          key: const Key('header-passes'),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 12,
                            vertical: 8,
                          ),
                          decoration: BoxDecoration(
                            color: scheme.surfaceContainerHigh,
                            borderRadius: BorderRadius.circular(16),
                          ),
                          child: Text(
                            l10n.gamesHdrPasses(
                              view.passesLeft,
                              passTotal < view.passesLeft
                                  ? view.passesLeft
                                  : passTotal,
                            ),
                            style: AppTypography.bodySm,
                          ),
                        ),
                      ),
                    ),
                ],
              ),
              ),
            ),
          ],
        ],
      ),
    );
  }

  /// The length of one countdown, if the options tell it.
  int? _totalMs() {
    final s = room.intOption('turn_seconds', 0);
    if (s > 0) return s * 1000;
    final seconds = room.intOption('seconds', 0);
    return seconds > 0 ? seconds * 1000 : null;
  }
}

class _PlayerChip extends StatelessWidget {
  const _PlayerChip({required this.player, required this.current});

  final RoomPlayer player;
  final bool current;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      key: Key('header-player-${player.id}'),
      padding: const EdgeInsetsDirectional.only(end: 10),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Stack(
            clipBehavior: Clip.none,
            alignment: Alignment.bottomCenter,
            children: [
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: PlayerDot(
                  name: player.name,
                  radius: current ? 26 : 20,
                  ring: current ? GameColors.orange : null,
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 1),
                decoration: BoxDecoration(
                  color: current
                      ? GameColors.brown
                      : scheme.surfaceContainerHigh,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  '${player.name} ${digits(player.score)}',
                  style: AppTypography.labelLg.copyWith(
                    fontSize: 12,
                    color: current ? Colors.white : scheme.onSurface,
                  ),
                ),
              ),
            ],
          ),
          if (current)
            Text(
              l10n.gamesTdTurn(player.name),
              key: const Key('header-turn'),
              style: AppTypography.labelLg.copyWith(
                fontSize: 12,
                color: GameColors.orange,
              ),
            ),
        ],
      ),
    );
  }
}

/// One segment per round: done emerald, now orange, left grey.
class SegmentBar extends StatelessWidget {
  const SegmentBar({required this.round, required this.rounds, super.key});

  final int round;
  final int rounds;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Row(
      key: const Key('segment-bar'),
      children: [
        for (var i = 1; i <= rounds; i++)
          Expanded(
            child: Container(
              key: Key(
                'segment-$i-${i < round
                    ? 'done'
                    : i == round
                    ? 'now'
                    : 'left'}',
              ),
              height: 6,
              margin: const EdgeInsets.symmetric(horizontal: 2),
              decoration: BoxDecoration(
                color: i < round
                    ? GameColors.emerald
                    : i == round
                    ? GameColors.orange
                    : scheme.surfaceContainerHigh,
                borderRadius: BorderRadius.circular(3),
              ),
            ),
          ),
      ],
    );
  }
}

/// A circular countdown to [deadline] (server time) with the time inside.
class CountdownRing extends StatefulWidget {
  const CountdownRing({
    required this.controller,
    required this.deadline,
    this.totalMs,
    super.key,
  });

  final RoomController controller;
  final int deadline;

  /// The length of the whole countdown; unknown: the longest time seen.
  final int? totalMs;

  @override
  State<CountdownRing> createState() => _CountdownRingState();
}

class _CountdownRingState extends State<CountdownRing> {
  Timer? _timer;
  int _seen = 0;

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(const Duration(milliseconds: 250), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final ms = widget.controller.remainingMs(widget.deadline);
    if (ms > _seen) _seen = ms;
    final total = widget.totalMs ?? _seen;
    final value = total <= 0 ? 0.0 : (ms / total).clamp(0.0, 1.0);
    return Semantics(
      label: l10n.gamesCountdown,
      child: SizedBox(
        key: const Key('countdown-ring'),
        width: 52,
        height: 52,
        child: Stack(
          alignment: Alignment.center,
          children: [
            SizedBox.expand(
              child: CircularProgressIndicator(
                value: value,
                strokeWidth: 5,
                color: GameColors.orange,
                backgroundColor: GameColors.peach,
              ),
            ),
            Text(
              clockText(ms),
              key: const Key('countdown-ring-text'),
              style: AppTypography.labelLg.copyWith(
                fontSize: 12,
                color: GameColors.orange,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
