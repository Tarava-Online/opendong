import 'dart:async';

import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'games_text.dart';

/// Sends an action of [playerId] and shows the error, if there is one.
/// Returns true when the server took it.
Future<bool> sendAction(
  BuildContext context,
  RoomController controller,
  String playerId,
  String type, {
  Map<String, Object?> data = const {},
}) async {
  final l10n = AppLocalizations.of(context);
  final messenger = ScaffoldMessenger.maybeOf(context);
  final error = await controller.act(playerId, type, data: data);
  if (error != null) {
    messenger?.showSnackBar(
      SnackBar(content: Text(gamesErrorText(l10n, error))),
    );
  }
  return error == null;
}

/// The scrolling body of a game phase: also works at text scale 1.3 on a
/// 360x640 phone.
class GamePage extends StatelessWidget {
  const GamePage({required this.children, super.key});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return SafeArea(
      child: SingleChildScrollView(
        padding: EdgeInsets.all(tokens.pageMargin),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: children,
        ),
      ),
    );
  }
}

enum BigButtonKind { filled, tonal, outlined }

/// A large tap area: at least 56 logical pixels high.
class BigButton extends StatelessWidget {
  const BigButton({
    required this.label,
    required this.onPressed,
    this.kind = BigButtonKind.filled,
    this.icon,
    super.key,
  });

  final String label;
  final VoidCallback? onPressed;
  final BigButtonKind kind;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    const style = ButtonStyle(
      minimumSize: WidgetStatePropertyAll(Size.fromHeight(56)),
    );
    final text = Text(label, textAlign: TextAlign.center);
    Widget button;
    if (icon == null) {
      button = switch (kind) {
        BigButtonKind.filled => FilledButton(
          style: style,
          onPressed: onPressed,
          child: text,
        ),
        BigButtonKind.tonal => FilledButton.tonal(
          style: style,
          onPressed: onPressed,
          child: text,
        ),
        BigButtonKind.outlined => OutlinedButton(
          style: style,
          onPressed: onPressed,
          child: text,
        ),
      };
    } else {
      final i = Icon(icon);
      button = switch (kind) {
        BigButtonKind.filled => FilledButton.icon(
          style: style,
          onPressed: onPressed,
          icon: i,
          label: text,
        ),
        BigButtonKind.tonal => FilledButton.tonalIcon(
          style: style,
          onPressed: onPressed,
          icon: i,
          label: text,
        ),
        BigButtonKind.outlined => OutlinedButton.icon(
          style: style,
          onPressed: onPressed,
          icon: i,
          label: text,
        ),
      };
    }
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: button,
    );
  }
}

/// A plain waiting state, also the answer to a phase this build does not
/// know.
class WaitingCard extends StatelessWidget {
  const WaitingCard({this.text, super.key});

  final String? text;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Padding(
      padding: EdgeInsets.all(tokens.spaceXl),
      child: Column(
        children: [
          const CircularProgressIndicator(),
          SizedBox(height: tokens.spaceLg),
          Text(
            text ?? l10n.gamesWaiting,
            key: const Key('games-waiting'),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

/// A big countdown to [deadline] (server time). It follows the controller's
/// corrected clock.
class Countdown extends StatefulWidget {
  const Countdown({
    required this.controller,
    required this.deadline,
    this.size = 56,
    super.key,
  });

  final RoomController controller;
  final int? deadline;
  final double size;

  @override
  State<Countdown> createState() => _CountdownState();
}

class _CountdownState extends State<Countdown> {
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
    final scheme = Theme.of(context).colorScheme;
    final ms = widget.controller.remainingMs(widget.deadline);
    final low = widget.deadline != null && ms <= 10000;
    return Semantics(
      label: l10n.gamesCountdown,
      child: Text(
        widget.deadline == null ? '' : clockText(ms),
        key: const Key('countdown'),
        textAlign: TextAlign.center,
        style: AppTypography.displayLg.copyWith(
          fontSize: widget.size,
          height: 1.1,
          color: low ? scheme.error : scheme.onSurface,
        ),
      ),
    );
  }
}

/// The two team scores; the acting team is marked.
class TeamScores extends StatelessWidget {
  const TeamScores({required this.scores, this.active, super.key});

  final List<int> scores;
  final int? active;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Row(
      children: [
        for (var team = 0; team < scores.length; team++) ...[
          if (team > 0) SizedBox(width: tokens.spaceMd),
          Expanded(
            child: Container(
              key: Key('team-score-$team'),
              padding: EdgeInsets.symmetric(
                vertical: tokens.spaceMd,
                horizontal: tokens.spaceSm,
              ),
              decoration: BoxDecoration(
                color: team == active
                    ? scheme.primaryContainer
                    : scheme.surfaceContainer,
                borderRadius: BorderRadius.circular(tokens.radiusMd),
              ),
              child: Column(
                children: [
                  Text(
                    l10n.gamesTeamN(team + 1),
                    style: AppTypography.labelLg.copyWith(
                      color: team == active
                          ? scheme.onPrimaryContainer
                          : scheme.onSurfaceVariant,
                    ),
                  ),
                  Text(
                    digits(scores[team]),
                    style: AppTypography.headlineLg.copyWith(
                      color: team == active
                          ? scheme.onPrimaryContainer
                          : scheme.onSurface,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ],
    );
  }
}

/// A yes/no vote: the question, the buttons and the tally. The eligible
/// players of this phone vote one after the other; the buttons are for the
/// first one who has no vote yet.
class VotePanel extends StatelessWidget {
  const VotePanel({
    required this.question,
    required this.room,
    required this.vote,
    required this.eligible,
    required this.onVote,
    this.yesLabel,
    this.noLabel,
    this.yesKey = const Key('vote-yes'),
    this.noKey = const Key('vote-no'),
    this.doneKey = const Key('vote-done'),
    this.tone,
    super.key,
  });

  final String question;
  final Room room;
  final VoteInfo vote;
  final bool Function(RoomPlayer) eligible;
  final void Function(String playerId, bool agree) onVote;
  final String? yesLabel;
  final String? noLabel;
  final Key yesKey;
  final Key noKey;
  final Key doneKey;

  /// When given, the buttons are pills of this palette, as wide as their
  /// text; else they are the big full-width buttons.
  final GameTone? tone;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final voters = room.mine.where(eligible).toList();
    final next = firstMine(
      room,
      (p) => eligible(p) && !vote.mine.containsKey(p.id),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          question,
          textAlign: TextAlign.center,
          style: AppTypography.headlineMd,
        ),
        SizedBox(height: tokens.spaceMd),
        if (next != null) ...[
          if (room.mine.length > 1)
            Text(
              next.name,
              key: const Key('vote-player'),
              textAlign: TextAlign.center,
              style: AppTypography.titleMd,
            ),
          if (tone case final t?)
            PillRow(
              children: [
                PillButton(
                  buttonKey: yesKey,
                  tone: t,
                  label: yesLabel ?? l10n.gamesVoteYes,
                  onPressed: () => onVote(next.id, true),
                ),
                PillButton(
                  buttonKey: noKey,
                  tone: t,
                  kind: PillKind.tonal,
                  label: noLabel ?? l10n.gamesVoteNo,
                  onPressed: () => onVote(next.id, false),
                ),
              ],
            )
          else ...[
            BigButton(
              key: yesKey,
              label: yesLabel ?? l10n.gamesVoteYes,
              onPressed: () => onVote(next.id, true),
            ),
            BigButton(
              key: noKey,
              label: noLabel ?? l10n.gamesVoteNo,
              kind: BigButtonKind.tonal,
              onPressed: () => onVote(next.id, false),
            ),
          ],
        ] else if (voters.isNotEmpty)
          Text(
            l10n.gamesVoted,
            key: doneKey,
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd.copyWith(
              color: tone?.ink ?? scheme.primary,
            ),
          ),
        SizedBox(height: tokens.spaceSm),
        Text(
          l10n.gamesVoteCount(vote.yes, vote.no),
          textAlign: TextAlign.center,
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
      ],
    );
  }
}

/// A rounded panel for the main message of a phase.
class BigPanel extends StatelessWidget {
  const BigPanel({required this.child, this.color, super.key});

  final Widget child;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      padding: EdgeInsets.all(tokens.spaceLg),
      margin: EdgeInsets.symmetric(vertical: tokens.spaceSm),
      decoration: BoxDecoration(
        color: color ?? scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(tokens.radiusLg),
      ),
      child: child,
    );
  }
}

/// The first of this phone's players that passes [test], or null.
RoomPlayer? firstMine(Room room, bool Function(RoomPlayer) test) {
  for (final p in room.mine) {
    if (test(p)) return p;
  }
  return null;
}
