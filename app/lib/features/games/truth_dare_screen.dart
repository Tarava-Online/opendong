import 'dart:async';

import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// All phases of truth or dare (contract section 4.2).
class TruthDareScreen extends StatelessWidget {
  const TruthDareScreen({
    required this.room,
    required this.controller,
    super.key,
  });

  final Room room;
  final RoomController controller;

  @override
  Widget build(BuildContext context) {
    final view = room.view;
    if (view is! TruthDareView) {
      return const GamePage(children: [WaitingCard()]);
    }
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final current = room.player(view.playerId);
    final mine = room.controls(view.playerId);
    final name = current?.name ?? '';
    return GameShell(
      room: room,
      controller: controller,
      children: [
        SizedBox(height: tokens.spaceMd),
        ..._phase(context, view, mine, name),
        ..._bottom(context, view, mine),
      ],
    );
  }

  GameTone _tone(BuildContext context) =>
      GamePalette.at(context, GameIds.truthDare);

  List<Widget> _phase(
    BuildContext context,
    TruthDareView view,
    bool mine,
    String name,
  ) {
    final l10n = AppLocalizations.of(context);
    final tone = _tone(context);
    final player = view.playerId;
    switch (view.phase) {
      case TruthDareView.choose:
        if (mine && player != null) {
          return [
            Text(
              l10n.gamesTdChoose,
              textAlign: TextAlign.center,
              style: AppTypography.titleMd,
            ),
            const SizedBox(height: 12),
            PillRow(
              children: [
                PillButton(
                  buttonKey: const Key('td-truth'),
                  tone: tone,
                  label: l10n.gamesTdTruth,
                  onPressed: () => sendAction(
                    context,
                    controller,
                    player,
                    'choose',
                    data: {'kind': 'truth'},
                  ),
                ),
                PillButton(
                  buttonKey: const Key('td-dare'),
                  tone: tone,
                  kind: PillKind.tonal,
                  label: l10n.gamesTdDare,
                  onPressed: () => sendAction(
                    context,
                    controller,
                    player,
                    'choose',
                    data: {'kind': 'dare'},
                  ),
                ),
              ],
            ),
          ];
        }
        return [WaitingCard(text: l10n.gamesTdWaitChoose(name))];
      case TruthDareView.cardPhase:
        return [_card(context, view), ..._hold(context, view, mine)];
      case TruthDareView.voting:
        return [
          _card(context, view),
          Text(
            l10n.gamesTdGroupVote,
            key: const Key('td-group-vote'),
            textAlign: TextAlign.center,
            style: AppTypography.labelLg.copyWith(
              decoration: TextDecoration.underline,
            ),
          ),
          VotePanel(
            question: l10n.gamesTdVoteQuestion,
            room: room,
            vote: view.vote,
            tone: tone,
            eligible: (p) => p.id != view.playerId,
            onVote: (playerId, agree) => sendAction(
              context,
              controller,
              playerId,
              'vote',
              data: {'agree': agree},
            ),
          ),
        ];
      default:
        return const [WaitingCard()];
    }
  }

  /// The player that sends `hold` and `resume`: the current player, else the
  /// host (with one of this phone's players).
  RoomPlayer? _holder(TruthDareView view, bool mine) {
    if (mine) return room.player(view.playerId);
    if (room.isHost) return firstMine(room, (_) => true);
    return null;
  }

  /// The hold pill and its hint, or the running hold with «ادامه».
  List<Widget> _hold(BuildContext context, TruthDareView view, bool mine) {
    final holder = _holder(view, mine);
    final card = view.card;
    if (holder == null || card == null || card.kind != 'dare') {
      return const [];
    }
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tone = _tone(context);
    final until = view.hold.until;
    if (until != null && controller.remainingMs(until) > 0) {
      return [
        Center(
          child: _HeldBanner(controller: controller, until: until, tone: tone),
        ),
        const SizedBox(height: 8),
        PillRow(
          children: [
            PillButton(
              buttonKey: const Key('td-resume'),
              tone: tone,
              icon: Icons.play_arrow_rounded,
              label: l10n.gamesTdResume,
              onPressed: () =>
                  sendAction(context, controller, holder.id, 'resume'),
            ),
          ],
        ),
      ];
    }
    if (!view.hold.canHold) return const [];
    return [
      Center(
        child: OutlinedButton.icon(
          key: const Key('td-hold'),
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(0, 48),
            padding: const EdgeInsets.symmetric(horizontal: 24),
            foregroundColor: tone.ink,
            side: BorderSide(color: scheme.outline),
            shape: const StadiumBorder(),
            textStyle: AppTypography.titleMd,
          ),
          onPressed: () => sendAction(context, controller, holder.id, 'hold'),
          icon: const Icon(Icons.pause_circle_outline, size: 22),
          label: Text(l10n.gamesTdHold),
        ),
      ),
      const SizedBox(height: 6),
      Text(
        l10n.gamesTdHoldHint,
        key: const Key('td-hold-hint'),
        textAlign: TextAlign.center,
        style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
      ),
    ];
  }

  Widget _card(BuildContext context, TruthDareView view) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final tone = _tone(context);
    final card = view.card;
    if (card == null) return const SizedBox.shrink();
    final truth = card.kind == 'truth';
    final other = room.player(card.otherId)?.name ?? '';
    return Container(
      key: const Key('td-card-panel'),
      margin: EdgeInsets.symmetric(vertical: tokens.spaceMd),
      padding: EdgeInsets.all(tokens.spaceLg),
      decoration: BoxDecoration(
        color: cardColor(scheme),
        borderRadius: BorderRadius.circular(32),
        boxShadow: softShadow,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Align(
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              decoration: BoxDecoration(
                color: tone.accentSoft,
                borderRadius: BorderRadius.circular(20),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    truth ? Icons.chat_bubble_outline : Icons.bolt,
                    size: 18,
                    color: tone.onAccentSoft,
                  ),
                  const SizedBox(width: 6),
                  Text(
                    truth ? l10n.gamesTdTruth : l10n.gamesTdDare,
                    style: AppTypography.labelLg.copyWith(
                      color: tone.onAccentSoft,
                    ),
                  ),
                ],
              ),
            ),
          ),
          SizedBox(height: tokens.spaceLg),
          Text(
            card.textWith(other.isEmpty ? l10n.gamesTdSomeone : other),
            key: const Key('td-card'),
            textAlign: TextAlign.center,
            style: AppTypography.headlineMd.copyWith(color: scheme.onSurface),
          ),
          SizedBox(height: tokens.spaceMd),
          Text(
            l10n.gamesTdCardsLeft(view.cardsLeft),
            textAlign: TextAlign.center,
            style: AppTypography.bodySm.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }

  /// The bottom row: «انجام دادم» and the pass of the current player, and the
  /// host's text button that skips the player of the turn (when that player is
  /// gone or asleep).
  List<Widget> _bottom(BuildContext context, TruthDareView view, bool mine) {
    final l10n = AppLocalizations.of(context);
    final tone = _tone(context);
    final player = view.playerId;
    final children = <Widget>[];
    if (view.phase == TruthDareView.cardPhase && mine && player != null) {
      children
        ..add(
          PillButton(
            buttonKey: const Key('td-done'),
            tone: tone,
            icon: Icons.check,
            label: l10n.gamesTdDid,
            onPressed: () => sendAction(context, controller, player, 'done'),
          ),
        )
        ..add(
          PillButton(
            buttonKey: const Key('td-pass'),
            tone: tone,
            kind: PillKind.tonal,
            label: view.freeSkip
                ? l10n.gamesTdPassFree
                : view.passesLeft > 0
                ? l10n.gamesTdPass(view.passesLeft)
                : l10n.gamesTdPassMinus,
            onPressed: () => sendAction(context, controller, player, 'pass'),
          ),
        );
    }
    final me = firstMine(room, (_) => true);
    if (room.isHost && view.phase != TruthDareView.finished && me != null) {
      children.add(
        TextButton(
          key: const Key('td-next'),
          style: TextButton.styleFrom(
            minimumSize: const Size(0, 48),
            foregroundColor: tone.ink,
            textStyle: AppTypography.titleMd,
          ),
          onPressed: () => sendAction(context, controller, me.id, 'next'),
          child: Text(l10n.gamesTdNext),
        ),
      );
    }
    if (children.isEmpty) return const [];
    return [const SizedBox(height: 16), PillRow(children: children)];
  }
}

/// «وقت نگه داشته شد» with the time left of the hold, ticking.
class _HeldBanner extends StatefulWidget {
  const _HeldBanner({
    required this.controller,
    required this.until,
    required this.tone,
  });

  final RoomController controller;
  final int until;
  final GameTone tone;

  @override
  State<_HeldBanner> createState() => _HeldBannerState();
}

class _HeldBannerState extends State<_HeldBanner> {
  Timer? _timer;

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
    final ms = widget.controller.remainingMs(widget.until);
    return Container(
      key: const Key('td-held'),
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      decoration: BoxDecoration(
        color: widget.tone.accentSoft,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(
            Icons.pause_circle_outline,
            size: 22,
            color: widget.tone.onAccentSoft,
          ),
          const SizedBox(width: 8),
          Flexible(
            child: Text(
              l10n.gamesTdHeld,
              style: AppTypography.titleMd.copyWith(
                color: widget.tone.onAccentSoft,
              ),
            ),
          ),
          const SizedBox(width: 12),
          Text(
            clockText(ms),
            key: const Key('td-held-left'),
            style: AppTypography.titleMd.copyWith(
              color: widget.tone.onAccentSoft,
            ),
          ),
        ],
      ),
    );
  }
}
