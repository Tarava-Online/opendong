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
  static const peach = Color(0xFFFFDCCB);
  static const brown = Color(0xFF42281E);
  static const danger = Color(0xFFB3261E);
}

/// What a game screen paints with, in one brightness. Every colour of the
/// restyled screens comes from here and nowhere else.
class GameTone {
  const GameTone({
    required this.ink,
    required this.onInk,
    required this.accent,
    required this.accentSoft,
    required this.onAccentSoft,
    required this.second,
    required this.series,
  });

  /// The strong colour: main button, ring, big text. Readable on the page.
  final Color ink;

  /// Text on [ink].
  final Color onInk;

  /// The decorative gold, saffron, brass or rose: rims, ticks, bars. Not text.
  final Color accent;

  /// A chip in the accent, and the text on it.
  final Color accentSoft;
  final Color onAccentSoft;

  /// The second hue (indigo, plum, brown, tea red); readable as text.
  final Color second;

  /// Three distinct colours for the parts of a chart.
  final List<Color> series;
}

/// The palette of each game, in ONE place: a [GameTone] per brightness. The
/// light hexes are the owner's mockups; the dark ones are lighter variants so
/// that text keeps a contrast of 4.5 on the dark surfaces.
abstract final class GamePalette {
  /// The palette of the results (the end of every game).
  static const results = 'results';

  /// Dark text for anything painted on an `accent` (it is always light).
  static const onAccent = Color(0xFF2A1A12);

  static const _pantomime = (
    light: GameTone(
      ink: Color(0xFF1B3434),
      onInk: Color(0xFFFFFFFF),
      accent: Color(0xFFE8B931),
      accentSoft: Color(0xFFFFE08F),
      onAccentSoft: Color(0xFF432A1E),
      second: Color(0xFF432A1E),
      series: [Color(0xFFE8B931), Color(0xFF1B3434), Color(0xFF8A6A55)],
    ),
    dark: GameTone(
      ink: Color(0xFFB6D4D3),
      onInk: Color(0xFF1B3434),
      accent: Color(0xFFE8B931),
      accentSoft: Color(0xFF4A3B0C),
      onAccentSoft: Color(0xFFFFE08F),
      second: Color(0xFFE6BEAD),
      series: [Color(0xFFE8B931), Color(0xFFB6D4D3), Color(0xFFC9A38F)],
    ),
  );

  static const _esmFamil = (
    light: GameTone(
      ink: Color(0xFF432A1E),
      onInk: Color(0xFFFFFFFF),
      accent: Color(0xFFC9A227),
      accentSoft: Color(0xFFF6E7B0),
      onAccentSoft: Color(0xFF432A1E),
      second: Color(0xFF2F3E7A),
      series: [Color(0xFFC9A227), Color(0xFF2F3E7A), Color(0xFF8A6A55)],
    ),
    dark: GameTone(
      ink: Color(0xFFE6BEAD),
      onInk: Color(0xFF3A2218),
      accent: Color(0xFFE3C04F),
      accentSoft: Color(0xFF4A3D10),
      onAccentSoft: Color(0xFFFFE9A8),
      second: Color(0xFFB4BFF2),
      series: [Color(0xFFE3C04F), Color(0xFFB4BFF2), Color(0xFFC9A38F)],
    ),
  );

  static const _results = (
    light: GameTone(
      ink: Color(0xFF432A1E),
      onInk: Color(0xFFFFFFFF),
      accent: Color(0xFFC9A227),
      accentSoft: Color(0xFFFFE08F),
      onAccentSoft: Color(0xFF432A1E),
      second: Color(0xFF3B1E3F),
      series: [Color(0xFFC9A227), Color(0xFF76527A), Color(0xFFD9A38F)],
    ),
    dark: GameTone(
      ink: Color(0xFFE6BEAD),
      onInk: Color(0xFF3A2218),
      accent: Color(0xFFE3C04F),
      accentSoft: Color(0xFF4A3D10),
      onAccentSoft: Color(0xFFFFE9A8),
      second: Color(0xFFE3BDEA),
      series: [Color(0xFFE3C04F), Color(0xFFC99BD0), Color(0xFFE8B5A2)],
    ),
  );

  // For the truth-or-dare screen (a later step): plum, brown, rose.
  static const _truthDare = (
    light: GameTone(
      ink: Color(0xFF3B1E3F),
      onInk: Color(0xFFFFFFFF),
      accent: Color(0xFFD9A38F),
      accentSoft: Color(0xFFF6DCD2),
      onAccentSoft: Color(0xFF3B1E3F),
      second: Color(0xFF432A1E),
      series: [Color(0xFFD9A38F), Color(0xFF76527A), Color(0xFF8A6A55)],
    ),
    dark: GameTone(
      ink: Color(0xFFE3BDEA),
      onInk: Color(0xFF2E1631),
      accent: Color(0xFFE8B5A2),
      accentSoft: Color(0xFF4A2E3E),
      onAccentSoft: Color(0xFFFFDFD3),
      second: Color(0xFFE6BEAD),
      series: [Color(0xFFE8B5A2), Color(0xFFC99BD0), Color(0xFFC9A38F)],
    ),
  );

  // For the chance and qahvechi screens (a later step): brown, brass, tea red.
  static const _chance = (
    light: GameTone(
      ink: Color(0xFF432A1E),
      onInk: Color(0xFFFFFFFF),
      accent: Color(0xFFC9A227),
      accentSoft: Color(0xFFF6E7B0),
      onAccentSoft: Color(0xFF432A1E),
      second: Color(0xFF8E1630),
      series: [Color(0xFFC9A227), Color(0xFF8E1630), Color(0xFF8A6A55)],
    ),
    dark: GameTone(
      ink: Color(0xFFE6BEAD),
      onInk: Color(0xFF3A2218),
      accent: Color(0xFFE3C04F),
      accentSoft: Color(0xFF4A3D10),
      onAccentSoft: Color(0xFFFFE9A8),
      second: Color(0xFFFFB3BE),
      series: [Color(0xFFE3C04F), Color(0xFFFFB3BE), Color(0xFFC9A38F)],
    ),
  );

  /// Every palette id: the game ids and [results].
  static const ids = [
    GameIds.pantomime,
    GameIds.esmFamil,
    results,
    GameIds.truthDare,
    GameIds.chance,
  ];

  /// The tone of [id] (a game id, or [results]) in [brightness]. An unknown
  /// id gets the results palette.
  static GameTone of(String id, Brightness brightness) {
    final pair = switch (id) {
      GameIds.pantomime => _pantomime,
      GameIds.esmFamil => _esmFamil,
      GameIds.truthDare => _truthDare,
      GameIds.chance => _chance,
      _ => _results,
    };
    return brightness == Brightness.dark ? pair.dark : pair.light;
  }

  /// The tone of [id] for the theme of [context].
  static GameTone at(BuildContext context, String id) =>
      of(id, Theme.of(context).brightness);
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

/// The title of a room in the list: the name the host gave it, else the name
/// of the game (of the mode, for a chance room) and the host.
String roomSummaryTitle(AppLocalizations l10n, RoomSummary room) {
  if (!room.known) return l10n.gamesNameUnknown;
  final name = room.name;
  if (name != null && name.isNotEmpty) return name;
  final game = GameTiles.titleOf(l10n, room.game, room.options, room.mode);
  return room.hostName.isEmpty ? game : '$game • ${room.hostName}';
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
    final tone = GamePalette.at(context, room.game);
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
                  tone: tone,
                  totalMs: _totalMs(),
                ),
            ],
          ),
          if (round != null && rounds != null && rounds > 0) ...[
            SizedBox(height: tokens.spaceSm),
            SegmentBar(round: round, rounds: rounds, tone: tone),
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
                    _PlayerChip(
                      player: p,
                      current: p.id == current?.id,
                      tone: tone,
                    ),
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
  const _PlayerChip({
    required this.player,
    required this.current,
    required this.tone,
  });

  final RoomPlayer player;
  final bool current;
  final GameTone tone;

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
                  ring: current ? tone.accent : null,
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 1),
                decoration: BoxDecoration(
                  color: current ? tone.ink : scheme.surfaceContainerHigh,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  '${player.name} ${digits(player.score)}',
                  style: AppTypography.labelLg.copyWith(
                    fontSize: 12,
                    color: current ? tone.onInk : scheme.onSurface,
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
                color: tone.second,
              ),
            ),
        ],
      ),
    );
  }
}

/// One segment per round: done in the ink, now in the accent, left grey.
class SegmentBar extends StatelessWidget {
  const SegmentBar({
    required this.round,
    required this.rounds,
    required this.tone,
    super.key,
  });

  final int round;
  final int rounds;
  final GameTone tone;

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
                    ? tone.ink
                    : i == round
                    ? tone.accent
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
    required this.tone,
    this.totalMs,
    super.key,
  });

  final RoomController controller;
  final int deadline;
  final GameTone tone;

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
                color: widget.tone.ink,
                backgroundColor: widget.tone.accentSoft,
              ),
            ),
            Text(
              clockText(ms),
              key: const Key('countdown-ring-text'),
              style: AppTypography.labelLg.copyWith(
                fontSize: 12,
                color: widget.tone.ink,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
