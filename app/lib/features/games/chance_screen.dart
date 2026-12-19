import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../profile/profile_widgets.dart';
import 'dice_table.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// All phases of the draw game (contract section 4.4). The result is always
/// the one of the server: the roll animation only runs through the names or
/// faces in order and then shows what the server picked.
class ChanceScreen extends StatelessWidget {
  const ChanceScreen({
    required this.room,
    required this.controller,
    super.key,
  });

  final Room room;
  final RoomController controller;

  @override
  Widget build(BuildContext context) {
    final view = room.view;
    if (view is! ChanceView) return const GamePage(children: [WaitingCard()]);
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final known = view.phase == ChanceView.ready || view.phase == ChanceView.shown;
    final candidates = view.mode == ChanceView.dice
        ? [for (var i = 1; i <= 6; i++) digits(i)]
        : [
            for (final p in room.players)
              if (!p.left) p.name,
          ];
    return GameShell(
      room: room,
      controller: controller,
      children: [
        Text(
          _modeName(l10n, view.mode),
          textAlign: TextAlign.center,
          style: AppTypography.labelLg,
        ),
        if (known)
          RollReveal(
            phase: view.phase,
            candidates: candidates,
            rolling: l10n.gamesChRolling,
            idle: _idle(context, view),
            result: _result(context, view),
            spinBuilder: view.mode == ChanceView.dice
                ? (i, candidate) => _diceSpin(l10n.gamesChRolling, i, candidate)
                : null,
          )
        else
          const WaitingCard(),
        SizedBox(height: tokens.spaceMd),
        _Weights(room: room, view: view),
        if (view.history.isNotEmpty) ...[
          SizedBox(height: tokens.spaceMd),
          _History(room: room, view: view),
        ],
        if (room.isHost) _finish(context),
      ],
    );
  }

  String _modeName(AppLocalizations l10n, String mode) => switch (mode) {
    ChanceView.chore => l10n.gamesModeChore,
    ChanceView.qahvechi => l10n.gamesModeQahvechi,
    ChanceView.dice => l10n.gamesModeDice,
    ChanceView.wheel => l10n.gamesModeWheel,
    _ => '',
  };

  RoomPlayer? get _adult => firstMine(room, (p) => p.isAdult);

  /// The player of this phone that rolls or goes on now: the one whose turn
  /// it is, or the host's own for the host. A server that names no turn
  /// leaves it to every phone, as before.
  RoomPlayer? _actor(ChanceView view) {
    final turn = view.turnId;
    if (turn == null) return _adult;
    final owner = room.player(turn);
    if (owner != null && !owner.left && room.controls(turn)) return owner;
    return room.isHost ? _adult : null;
  }

  /// «Whose turn» for a phone that may not roll or go on.
  Widget _turnNote(BuildContext context, ChanceView view) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final owner = room.player(view.turnId);
    if (owner == null) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Text(
        l10n.uxGamesTurnOf(owner.name),
        key: const Key('ch-turn'),
        textAlign: TextAlign.center,
        style: AppTypography.titleMd.copyWith(color: scheme.onSurfaceVariant),
      ),
    );
  }

  /// The table while the dice run through their faces.
  Widget _diceSpin(String rolling, int i, String candidate) => DiceTable(
    faces: (i % 6 + 1, (i + 2) % 6 + 1),
    pill: Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(rolling, style: AppTypography.bodySm),
        Text(candidate, key: const Key('ch-spin')),
      ],
    ),
  );

  Widget _idle(BuildContext context, ChanceView view) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tone = GamePalette.at(context, GameIds.chance);
    final roller = _actor(view);
    final dice = view.mode == ChanceView.dice;
    final next = room.player(view.nextId);
    final faces = view.faceWeights ?? const <int>[];
    final total = faces.fold<int>(0, (sum, w) => sum + w);
    final odds = [
      if (total > 0)
        for (var i = 0; i < faces.length; i++)
          '${digits(i + 1)}=${digits((faces[i] * 100 / total).round())}٪',
    ].join('  ');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (dice)
          const Padding(
            padding: EdgeInsets.only(bottom: 16),
            child: DiceTable(faces: (4, 2)),
          ),
        if (odds.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(
              next == null
                  ? '${l10n.gamesChDiceOdds}: $odds'
                  : '${l10n.gamesChDiceOddsFor(next.name)}: $odds',
              key: const Key('ch-dice-odds'),
              textAlign: TextAlign.center,
              style: AppTypography.bodySm.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
          ),
        if (roller != null && dice)
          PillRow(
            children: [
              PillButton(
                buttonKey: const Key('ch-roll'),
                tone: tone,
                icon: Icons.casino_outlined,
                label: l10n.gamesChDiceRoll,
                onPressed: () =>
                    sendAction(context, controller, roller.id, 'roll'),
              ),
            ],
          )
        else if (roller != null)
          PillRow(
            children: [
              PillButton(
                buttonKey: const Key('ch-roll'),
                tone: tone,
                label: l10n.gamesChRoll,
                onPressed: () =>
                    sendAction(context, controller, roller.id, 'roll'),
              ),
            ],
          ),
        if (roller == null) _turnNote(context, view),
      ],
    );
  }

  Widget _result(BuildContext context, ChanceView view) {
    final l10n = AppLocalizations.of(context);
    final picked = room.player(view.pickedId);
    final name = picked?.name ?? '';
    final next = _actor(view);

    Widget headline(String text) => Text(
      text,
      key: const Key('ch-result'),
      textAlign: TextAlign.center,
      style: AppTypography.headlineMd,
    );

    final List<Widget> body = switch (view.mode) {
      ChanceView.chore => [
        if (view.cardText != null)
          Text(
            view.cardText!,
            key: const Key('ch-card'),
            textAlign: TextAlign.center,
            style: AppTypography.headlineLg,
          ),
        const SizedBox(height: 8),
        headline(l10n.gamesChChoreFor(name)),
      ],
      ChanceView.qahvechi => [headline(l10n.gamesChServes(name))],
      ChanceView.dice => const [],
      ChanceView.wheel => [headline(l10n.gamesChWheelFor(name))],
      _ => [headline(name)],
    };

    if (view.mode == ChanceView.dice) {
      return _diceResult(context, view, picked, name, next);
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        BigPanel(child: Column(children: body)),
        if (view.mode == ChanceView.qahvechi &&
            room.mine.any((p) => p.id != view.pickedId))
          VotePanel(
            question: l10n.gamesChRate,
            room: room,
            vote: view.ratings,
            eligible: (p) => p.id != view.pickedId,
            yesLabel: l10n.gamesChRateGood,
            noLabel: l10n.gamesChRateBad,
            yesKey: const Key('ch-rate-yes'),
            noKey: const Key('ch-rate-no'),
            doneKey: const Key('ch-rated'),
            onVote: (playerId, agree) => sendAction(
              context,
              controller,
              playerId,
              'rate',
              data: {'agree': agree},
            ),
          ),
        if (next != null)
          BigButton(
            key: const Key('ch-next'),
            label: l10n.gamesChNext,
            onPressed: () => sendAction(context, controller, next.id, 'next'),
          )
        else
          _turnNote(context, view),
        if (view.mode == ChanceView.chore && room.controls(view.pickedId))
          BigButton(
            key: const Key('ch-swap'),
            label: l10n.gamesChSwap,
            kind: BigButtonKind.outlined,
            onPressed: () =>
                sendAction(context, controller, view.pickedId!, 'swap'),
          ),
      ],
    );
  }

  /// The dice mode of a shown pick: the table with the result pill, and a
  /// plain link to the next player. The face and the sips are the server's.
  Widget _diceResult(
    BuildContext context,
    ChanceView view,
    RoomPlayer? picked,
    String name,
    RoomPlayer? next,
  ) {
    final l10n = AppLocalizations.of(context);
    final tone = GamePalette.at(context, GameIds.chance);
    final face = view.face;
    final sips = switch (face) {
      5 => l10n.gamesChChoose,
      6 => l10n.gamesChEveryone,
      _ when view.sips == null => '',
      _ when picked != null && picked.softDrinks => l10n.gamesChSipsYoung(
        view.sips!,
      ),
      _ => l10n.gamesChSips(view.sips!),
    };
    final headline = [
      if (face != null) l10n.gamesChDiceCame(digits(face)),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        DiceTable(
          faces: face == null ? (4, 2) : (face, face % 6 + 1),
          pill: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                [...headline, name].where((s) => s.isNotEmpty).join(': '),
                key: const Key('ch-result'),
                textAlign: TextAlign.center,
              ),
              if (sips.isNotEmpty)
                Text(
                  sips,
                  key: const Key('ch-sips'),
                  textAlign: TextAlign.center,
                  style: AppTypography.bodyMd,
                ),
            ],
          ),
        ),
        // Faces 5 and 6 can reach anybody, so the room is told once for all.
        if ((face == 5 || face == 6) &&
            room.players.any((p) => !p.left && p.softDrinks))
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(
              l10n.gamesChYoungNote,
              key: const Key('ch-young-note'),
              textAlign: TextAlign.center,
              style: AppTypography.bodyMd,
            ),
          ),
        if (next != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: TextButton(
              key: const Key('ch-next'),
              style: TextButton.styleFrom(
                minimumSize: const Size(0, 52),
                foregroundColor: tone.ink,
                textStyle: AppTypography.titleMd,
              ),
              onPressed: () =>
                  sendAction(context, controller, next.id, 'next'),
              child: Text(l10n.gamesChDiceNext),
            ),
          )
        else
          _turnNote(context, view),
      ],
    );
  }

  Widget _finish(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final me = firstMine(room, (_) => true);
    if (me == null) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: TextButton(
        key: const Key('ch-finish'),
        style: TextButton.styleFrom(minimumSize: const Size.fromHeight(48)),
        onPressed: () async {
          final yes = await confirmDialog(
            context,
            title: l10n.gamesChFinishQuestion,
            confirmLabel: l10n.gamesChFinish,
          );
          if (yes && context.mounted) {
            await sendAction(context, controller, me.id, 'finish');
          }
        },
        child: Text(l10n.gamesChFinish),
      ),
    );
  }
}

/// The area of the roll. Before a roll it shows [idle]; when the phase turns
/// to `shown` it runs through [candidates] in their order for a moment, then
/// shows [result]. Nothing here is random.
class RollReveal extends StatefulWidget {
  const RollReveal({
    required this.phase,
    required this.candidates,
    required this.rolling,
    required this.idle,
    required this.result,
    this.duration = const Duration(milliseconds: 1500),
    this.spinBuilder,
    super.key,
  });

  /// What shows while rolling, from the step and its candidate; null: the
  /// plain panel with the candidate.
  final Widget Function(int index, String candidate)? spinBuilder;

  final String phase;
  final List<String> candidates;
  final String rolling;
  final Widget idle;
  final Widget result;
  final Duration duration;

  @override
  State<RollReveal> createState() => _RollRevealState();
}

class _RollRevealState extends State<RollReveal>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c;

  @override
  void initState() {
    super.initState();
    _c = AnimationController(
      vsync: this,
      duration: widget.duration,
      // Joining in the middle of a round shows the result at once.
      value: widget.phase == ChanceView.shown ? 1 : 0,
    );
  }

  @override
  void didUpdateWidget(RollReveal old) {
    super.didUpdateWidget(old);
    if (old.phase != ChanceView.shown && widget.phase == ChanceView.shown) {
      _c.forward(from: 0);
    } else if (widget.phase != ChanceView.shown) {
      _c.value = 0;
    }
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (widget.phase != ChanceView.shown) return widget.idle;
    return AnimatedBuilder(
      animation: _c,
      builder: (context, _) {
        if (_c.value >= 1 || widget.candidates.isEmpty) return widget.result;
        // Twelve steps through the list, in order.
        final i = (_c.value * 12).floor() % widget.candidates.length;
        final spin = widget.spinBuilder;
        if (spin != null) return spin(i, widget.candidates[i]);
        return BigPanel(
          child: Column(
            children: [
              Text(
                widget.rolling,
                style: AppTypography.bodySm,
              ),
              Text(
                widget.candidates[i],
                key: const Key('ch-spin'),
                textAlign: TextAlign.center,
                style: AppTypography.displayLgMobile,
              ),
            ],
          ),
        );
      },
    );
  }
}

/// The weight of every player, always visible.
class _Weights extends StatelessWidget {
  const _Weights({required this.room, required this.view});

  final Room room;
  final ChanceView view;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tone = GamePalette.at(context, GameIds.chance);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final weights = view.weights.isNotEmpty
        ? view.weights
        : [
            for (final p in room.players)
              if (!p.left) ChanceWeight(playerId: p.id, weight: 100),
          ];
    final total = weights.fold<int>(0, (sum, w) => sum + w.weight);
    return Column(
      key: const Key('ch-weights'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(l10n.gamesChWeights, style: AppTypography.titleMd),
        SizedBox(height: tokens.spaceSm),
        for (final w in weights)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Row(
              key: Key('weight-${w.playerId}'),
              children: [
                Expanded(
                  flex: 3,
                  child: Text(
                    room.player(w.playerId)?.name ?? '',
                    overflow: TextOverflow.ellipsis,
                    style: w.playerId == view.pickedId
                        ? AppTypography.labelLg.copyWith(color: tone.second)
                        : AppTypography.bodyMd,
                  ),
                ),
                Expanded(
                  flex: 4,
                  child: Padding(
                    padding: EdgeInsets.symmetric(horizontal: tokens.spaceSm),
                    child: LinearProgressIndicator(
                      value: total == 0 ? 0 : w.weight / total,
                      color: tone.accent,
                      backgroundColor: tone.accentSoft,
                      minHeight: 8,
                      borderRadius: BorderRadius.circular(4),
                    ),
                  ),
                ),
                SizedBox(
                  width: 48,
                  child: Text(
                    '${digits(total == 0 ? 0 : (w.weight * 100 / total).round())}٪',
                    textAlign: TextAlign.end,
                    style: AppTypography.bodySm,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

/// The last results.
class _History extends StatelessWidget {
  const _History({required this.room, required this.view});

  final Room room;
  final ChanceView view;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Column(
      key: const Key('ch-history'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(l10n.gamesChHistory, style: AppTypography.titleMd),
        for (final h in view.history)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 2),
            child: Text(
              [
                room.player(h.playerId)?.name ?? '',
                if (h.text != null) h.text!,
                if (h.face != null) l10n.gamesChFace(h.face!),
              ].where((s) => s.isNotEmpty).join(' • '),
              style: AppTypography.bodySm.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
          ),
      ],
    );
  }
}
