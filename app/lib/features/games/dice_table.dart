import 'package:flutter/material.dart';

import '../../theme/app_typography.dart';
import 'game_style.dart';

/// The wood of the coffee-house table and the tea red of its dice. Fixed in
/// both brightnesses: the table is a picture, not a surface of the theme.
const _wood = Color(0xFF42281E);
const _woodDot = Color(0xFF5A3A2A);
const _cream = Color(0xFFFFF8F1);

/// Where the pips of each face sit on a 3x3 grid (column, row).
const _pips = <int, List<(int, int)>>{
  1: [(1, 1)],
  2: [(0, 0), (2, 2)],
  3: [(0, 0), (1, 1), (2, 2)],
  4: [(0, 0), (2, 0), (0, 2), (2, 2)],
  5: [(0, 0), (2, 0), (1, 1), (0, 2), (2, 2)],
  6: [(0, 0), (2, 0), (0, 1), (2, 1), (0, 2), (2, 2)],
};

/// A tea-red die with the pips of [face] (1 to 6), drawn in code.
class TeaDie extends StatelessWidget {
  const TeaDie({
    required this.face,
    this.size = 84,
    this.turns = 0,
    super.key,
  });

  final int face;
  final double size;

  /// A slight tilt, in turns (0.02 is about seven degrees).
  final double turns;

  @override
  Widget build(BuildContext context) {
    final tea = GamePalette.of(
      'chance',
      Brightness.light,
    ).second;
    return ExcludeSemantics(
      child: Transform.rotate(
        angle: turns * 6.283185307179586,
        child: CustomPaint(
          size: Size.square(size),
          painter: _DiePainter(face: face.clamp(1, 6), color: tea),
        ),
      ),
    );
  }
}

class _DiePainter extends CustomPainter {
  _DiePainter({required this.face, required this.color});

  final int face;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    final body = RRect.fromRectAndRadius(rect, Radius.circular(size.width * 0.2));
    canvas.drawShadow(Path()..addRRect(body), const Color(0xFF000000), 8, true);
    canvas.drawRRect(
      body,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Color.lerp(color, Colors.white, 0.14)!, color],
        ).createShader(rect),
    );
    final pad = size.width * 0.24;
    final step = (size.width - pad * 2) / 2;
    final pip = Paint()..color = _cream;
    for (final (c, r) in _pips[face]!) {
      canvas.drawCircle(
        Offset(pad + step * c, pad + step * r),
        size.width * 0.075,
        pip,
      );
    }
  }

  @override
  bool shouldRepaint(_DiePainter old) =>
      old.face != face || old.color != color;
}

/// The dots of the table cloth: rows of brass discs, every other row shifted.
class _ClothPainter extends CustomPainter {
  _ClothPainter({required this.brass});

  final Color brass;

  @override
  void paint(Canvas canvas, Size size) {
    const gap = 40.0;
    final big = Paint()..color = brass.withValues(alpha: 0.22);
    final small = Paint()..color = _woodDot.withValues(alpha: 0.7);
    var row = 0;
    for (var y = 0.0; y < size.height + gap; y += gap, row++) {
      final shift = row.isOdd ? gap / 2 : 0.0;
      for (var x = -gap; x < size.width + gap; x += gap) {
        canvas.drawCircle(Offset(x + shift, y), 14, big);
        canvas.drawCircle(Offset(x + shift + gap / 2, y + gap / 2), 11, small);
      }
    }
  }

  @override
  bool shouldRepaint(_ClothPainter old) => old.brass != brass;
}

/// The table of the dice mode: dark wood with a brass rim and a pattern of
/// discs, two tea-red dice and a pill with the result under them.
class DiceTable extends StatelessWidget {
  const DiceTable({
    required this.faces,
    this.pill,
    super.key,
  });

  /// The faces of the two dice.
  final (int, int) faces;

  /// The text of the pill under the dice, or null for none.
  final Widget? pill;

  @override
  Widget build(BuildContext context) {
    final brass = GamePalette.of('chance', Brightness.light).accent;
    return Container(
      key: const Key('ch-table'),
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(
        color: _wood,
        borderRadius: BorderRadius.circular(28),
        border: Border.all(color: brass.withValues(alpha: 0.6), width: 3),
        boxShadow: const [
          BoxShadow(color: Color(0x33000000), blurRadius: 24, offset: Offset(0, 8)),
        ],
      ),
      child: CustomPaint(
        painter: _ClothPainter(brass: brass),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 36),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  TeaDie(face: faces.$1, turns: -0.02),
                  const SizedBox(width: 24),
                  TeaDie(face: faces.$2, turns: 0.015),
                ],
              ),
              if (pill != null) ...[
                const SizedBox(height: 28),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 24,
                    vertical: 12,
                  ),
                  decoration: BoxDecoration(
                    color: _cream,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: DefaultTextStyle(
                    style: AppTypography.titleMd.copyWith(color: _wood),
                    textAlign: TextAlign.center,
                    child: pill!,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
