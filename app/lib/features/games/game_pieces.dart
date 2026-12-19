import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_typography.dart';
import 'game_style.dart';
import 'games_text.dart';

/// The soft, warm shadow under a card.
const softShadow = [
  BoxShadow(color: Color(0x26432A1E), blurRadius: 24, offset: Offset(0, 8)),
];

/// The colour of a card on the page, in both themes.
Color cardColor(ColorScheme scheme) => scheme.brightness == Brightness.light
    ? scheme.surfaceContainerLowest
    : scheme.surfaceContainerHigh;

enum PillKind { filled, tonal }

/// A pill that is as wide as its content, whatever the column it is in.
/// [buttonKey] is the key of the button itself.
class PillButton extends StatelessWidget {
  const PillButton({
    required this.label,
    required this.onPressed,
    required this.tone,
    this.kind = PillKind.filled,
    this.icon,
    this.buttonKey,
    super.key,
  });

  final String label;
  final VoidCallback? onPressed;
  final GameTone tone;
  final PillKind kind;
  final IconData? icon;
  final Key? buttonKey;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final filled = kind == PillKind.filled;
    final bg = filled ? tone.ink : scheme.surfaceContainerHigh;
    final fg = filled ? tone.onInk : tone.ink;
    return Align(
      widthFactor: 1,
      child: FilledButton(
        key: buttonKey,
        onPressed: onPressed,
        style: FilledButton.styleFrom(
          backgroundColor: bg,
          foregroundColor: fg,
          disabledBackgroundColor: scheme.surfaceContainerHigh,
          disabledForegroundColor: scheme.onSurface.withValues(alpha: 0.38),
          minimumSize: const Size(0, 52),
          padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 12),
          shape: const StadiumBorder(),
          textStyle: AppTypography.titleMd,
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (icon != null) ...[Icon(icon, size: 22), const SizedBox(width: 8)],
            Flexible(child: Text(label, textAlign: TextAlign.center)),
          ],
        ),
      ),
    );
  }
}

/// Pills side by side; they wrap when the screen is narrow.
class PillRow extends StatelessWidget {
  const PillRow({required this.children, super.key});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Wrap(
    alignment: WrapAlignment.center,
    crossAxisAlignment: WrapCrossAlignment.center,
    spacing: 12,
    runSpacing: 8,
    children: children,
  );
}

/// A small rounded label.
class InfoChip extends StatelessWidget {
  const InfoChip({
    required this.text,
    required this.background,
    required this.foreground,
    this.textKey,
    super.key,
  });

  final String text;
  final Color background;
  final Color foreground;

  /// The key of the [Text] inside.
  final Key? textKey;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
    decoration: BoxDecoration(
      color: background,
      borderRadius: BorderRadius.circular(999),
    ),
    child: Text(
      text,
      key: textKey,
      style: AppTypography.labelLg.copyWith(color: foreground),
    ),
  );
}

/// The length of one countdown of [room], if the options tell it.
int? roomTotalMs(Room room) {
  final s = room.intOption('turn_seconds', 0);
  if (s > 0) return s * 1000;
  final seconds = room.intOption('seconds', 0);
  return seconds > 0 ? seconds * 1000 : null;
}

/// «دور ۲ از ۵» for the view of [room]; null when no round is known.
String? roundLine(AppLocalizations l10n, Room room) {
  final view = room.view;
  if (view == null) return null;
  var round = view.progress?.round;
  var rounds = view.progress?.rounds;
  if (view is PantomimeView) {
    round ??= view.round;
    rounds ??= view.rounds;
  } else if (view is EsmFamilView) {
    round ??= view.round;
    rounds ??= view.rounds;
  }
  if (round == null) return null;
  return rounds == null
      ? l10n.gamesHdrRoundN(round)
      : l10n.gamesRoundOf(round, rounds);
}

/// A ring that empties as the time to [deadline] (server time) runs out, with
/// the time in the middle. In the last ten seconds it turns to the error
/// colour of the theme.
class PaletteRing extends StatefulWidget {
  const PaletteRing({
    required this.controller,
    required this.deadline,
    required this.tone,
    this.totalMs,
    this.size = 168,
    this.fontSize = 44,
    this.color,
    super.key,
  });

  final RoomController controller;
  final int deadline;
  final GameTone tone;
  final int? totalMs;
  final double size;
  final double fontSize;

  /// The colour of the ring; the ink of [tone] when null.
  final Color? color;

  @override
  State<PaletteRing> createState() => _PaletteRingState();
}

class _PaletteRingState extends State<PaletteRing> {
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
    final scheme = Theme.of(context).colorScheme;
    final ms = widget.controller.remainingMs(widget.deadline);
    if (ms > _seen) _seen = ms;
    final total = widget.totalMs ?? _seen;
    final value = total <= 0 ? 0.0 : (ms / total).clamp(0.0, 1.0);
    final low = ms <= 10000;
    final color = low ? scheme.error : (widget.color ?? widget.tone.ink);
    return Semantics(
      label: l10n.gamesCountdown,
      child: SizedBox(
        key: const Key('countdown-ring'),
        width: widget.size,
        height: widget.size,
        child: CustomPaint(
          painter: _RingPainter(
            value: value,
            color: color,
            track: scheme.outlineVariant.withValues(alpha: 0.6),
            stroke: widget.size / 12,
          ),
          child: Center(
            child: MediaQuery.withNoTextScaling(
              child: Text(
                clockText(ms),
                key: const Key('countdown'),
                style: AppTypography.displayLg.copyWith(
                  fontSize: widget.fontSize,
                  height: 1.1,
                  color: color,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _RingPainter extends CustomPainter {
  _RingPainter({
    required this.value,
    required this.color,
    required this.track,
    required this.stroke,
  });

  final double value;
  final Color color;
  final Color track;
  final double stroke;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    final arc = rect.deflate(stroke / 2);
    final paint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = stroke
      ..strokeCap = StrokeCap.round;
    canvas.drawArc(arc, 0, math.pi * 2, false, paint..color = track);
    if (value > 0) {
      canvas.drawArc(
        arc,
        -math.pi / 2,
        math.pi * 2 * value,
        false,
        paint..color = color,
      );
    }
  }

  @override
  bool shouldRepaint(_RingPainter old) =>
      old.value != value || old.color != color || old.track != track;
}

/// The two scores of a team game as white pills with a gold badge.
class TeamChips extends StatelessWidget {
  const TeamChips({
    required this.scores,
    required this.tone,
    this.active,
    super.key,
  });

  final List<int> scores;
  final GameTone tone;
  final int? active;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Wrap(
      alignment: WrapAlignment.center,
      spacing: 12,
      runSpacing: 8,
      children: [
        for (var team = 0; team < scores.length; team++)
          Container(
            key: Key('team-score-$team'),
            padding: const EdgeInsetsDirectional.fromSTEB(20, 8, 8, 8),
            decoration: BoxDecoration(
              color: cardColor(scheme),
              borderRadius: BorderRadius.circular(999),
              border: team == active
                  ? Border.all(color: tone.accent, width: 2)
                  : null,
              boxShadow: softShadow,
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  l10n.gamesTeamN(team + 1),
                  style: AppTypography.titleMd.copyWith(color: scheme.onSurface),
                ),
                const SizedBox(width: 12),
                Container(
                  constraints: const BoxConstraints(minWidth: 44),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 14,
                    vertical: 6,
                  ),
                  decoration: BoxDecoration(
                    color: tone.accent,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    digits(scores[team]),
                    textAlign: TextAlign.center,
                    style: AppTypography.titleMd.copyWith(
                      color: GamePalette.onAccent,
                    ),
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}
