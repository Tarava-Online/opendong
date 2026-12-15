import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// What the host chose for a new room.
class OpenRoomRequest {
  const OpenRoomRequest({required this.level, required this.options});

  final String level;
  final Map<String, Object?> options;
}

/// Levels this version offers; `adult` is refused by the server (ADR-0016).
const _offeredLevels = ['family', 'friends'];

/// Default columns of esm-famil, in the order of the contract.
const _esmColumnsAll = [
  'name',
  'family',
  'city',
  'country',
  'food',
  'animal',
  'fruit',
  'color',
  'thing',
  'flower',
  'job',
  'car',
];
const _esmColumnsDefault = {
  'name',
  'family',
  'city',
  'food',
  'animal',
  'fruit',
  'color',
  'thing',
};

/// Asks for the level and the options of [info]. Null when dismissed.
Future<OpenRoomRequest?> showOpenRoomSheet(
  BuildContext context,
  GameInfo info,
) => showModalBottomSheet<OpenRoomRequest>(
  context: context,
  isScrollControlled: true,
  useSafeArea: true,
  builder: (context) => OpenRoomSheet(info: info),
);

class OpenRoomSheet extends StatefulWidget {
  const OpenRoomSheet({required this.info, super.key});

  final GameInfo info;

  @override
  State<OpenRoomSheet> createState() => _OpenRoomSheetState();
}

class _OpenRoomSheetState extends State<OpenRoomSheet> {
  late String _level;
  int _rounds = 2;
  int _seconds = 60;
  String _balance = 'random';
  int _cards = 20;
  String _mode = ChanceView.chore;
  final Set<String> _columns = {..._esmColumnsDefault};

  List<String> get _levels {
    final offered = [
      for (final l in widget.info.levels)
        if (_offeredLevels.contains(l)) l,
    ];
    return offered.isEmpty ? const ['family'] : offered;
  }

  @override
  void initState() {
    super.initState();
    _level = _levels.first;
    if (widget.info.game == GameIds.esmFamil) {
      _rounds = 3;
      _seconds = 120;
    }
  }

  Map<String, Object?> _options() => switch (widget.info.game) {
    GameIds.pantomime => {
      'rounds': _rounds,
      'seconds': _seconds,
      'balance': _balance,
    },
    GameIds.truthDare => {'cards': _cards},
    GameIds.esmFamil => {
      'rounds': _rounds,
      'seconds': _seconds,
      'columns': [
        for (final c in _esmColumnsAll)
          if (_columns.contains(c)) c,
      ],
    },
    GameIds.chance => {'mode': _mode},
    _ => const <String, Object?>{},
  };

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final game = widget.info.game;
    final bottom = MediaQuery.viewInsetsOf(context).bottom;
    return SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(
        tokens.pageMargin,
        tokens.pageMargin,
        tokens.pageMargin,
        tokens.pageMargin + bottom,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '${l10n.gamesOpenTitle}: ${gameName(l10n, game)}',
            style: AppTypography.headlineMd,
          ),
          SizedBox(height: tokens.spaceMd),
          _choice<String>(
            title: l10n.gamesLevelLabel,
            name: 'level',
            values: _levels,
            selected: _level,
            label: (v) => levelName(l10n, v),
            onPick: (v) => setState(() => _level = v),
          ),
          if (game == GameIds.pantomime) ...[
            _choice<int>(
              title: l10n.gamesOptRounds,
              name: 'rounds',
              values: const [1, 2, 3, 4, 5],
              selected: _rounds,
              label: digits,
              onPick: (v) => setState(() => _rounds = v),
            ),
            _choice<int>(
              title: l10n.gamesOptSeconds,
              name: 'seconds',
              values: const [30, 45, 60, 90, 120, 180],
              selected: _seconds,
              label: digits,
              onPick: (v) => setState(() => _seconds = v),
            ),
            _choice<String>(
              title: l10n.gamesOptBalance,
              name: 'balance',
              values: const ['random', 'keep'],
              selected: _balance,
              label: (v) => v == 'keep'
                  ? l10n.gamesBalanceKeep
                  : l10n.gamesBalanceRandom,
              onPick: (v) => setState(() => _balance = v),
            ),
          ],
          if (game == GameIds.truthDare)
            _choice<int>(
              title: l10n.gamesOptCards,
              name: 'cards',
              values: const [10, 20, 30, 40, 60],
              selected: _cards,
              label: digits,
              onPick: (v) => setState(() => _cards = v),
            ),
          if (game == GameIds.esmFamil) ...[
            _choice<int>(
              title: l10n.gamesOptRounds,
              name: 'rounds',
              values: const [1, 2, 3, 5, 10],
              selected: _rounds,
              label: digits,
              onPick: (v) => setState(() => _rounds = v),
            ),
            _choice<int>(
              title: l10n.gamesOptSeconds,
              name: 'seconds',
              values: const [60, 90, 120, 180, 300],
              selected: _seconds,
              label: digits,
              onPick: (v) => setState(() => _seconds = v),
            ),
            _columnsPicker(l10n),
          ],
          if (game == GameIds.chance) ...[
            _choice<String>(
              title: l10n.gamesOptMode,
              name: 'mode',
              values: const [
                ChanceView.chore,
                ChanceView.qahvechi,
                ChanceView.dice,
                ChanceView.wheel,
              ],
              selected: _mode,
              label: (v) => _modeName(l10n, v),
              onPick: (v) => setState(() => _mode = v),
            ),
            Text(
              _modeHint(l10n, _mode),
              key: const Key('opt-mode-hint'),
              style: AppTypography.bodySm.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
            ),
          ],
          SizedBox(height: tokens.spaceLg),
          BigButton(
            key: const Key('open-room-submit'),
            label: l10n.gamesOpenButton,
            onPressed: () => Navigator.of(
              context,
            ).pop(OpenRoomRequest(level: _level, options: _options())),
          ),
        ],
      ),
    );
  }

  String _modeName(AppLocalizations l10n, String mode) => switch (mode) {
    ChanceView.chore => l10n.gamesModeChore,
    ChanceView.qahvechi => l10n.gamesModeQahvechi,
    ChanceView.dice => l10n.gamesModeDice,
    _ => l10n.gamesModeWheel,
  };

  String _modeHint(AppLocalizations l10n, String mode) => switch (mode) {
    ChanceView.chore => l10n.gamesModeChoreHint,
    ChanceView.qahvechi => l10n.gamesModeQahvechiHint,
    ChanceView.dice => l10n.gamesModeDiceHint,
    _ => l10n.gamesModeWheelHint,
  };

  Widget _choice<T>({
    required String title,
    required String name,
    required List<T> values,
    required T selected,
    required String Function(T) label,
    required void Function(T) onPick,
  }) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: AppTypography.labelLg),
          Wrap(
            spacing: 8,
            children: [
              for (final v in values)
                ChoiceChip(
                  key: Key('opt-$name-$v'),
                  label: Text(label(v)),
                  selected: v == selected,
                  onSelected: (_) => onPick(v),
                ),
            ],
          ),
        ],
      ),
    );
  }

  /// At least 3 and at most 10 columns.
  Widget _columnsPicker(AppLocalizations l10n) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(l10n.gamesOptColumns, style: AppTypography.labelLg),
          Wrap(
            spacing: 8,
            children: [
              for (final c in _esmColumnsAll)
                FilterChip(
                  key: Key('opt-column-$c'),
                  label: Text(columnName(l10n, c)),
                  selected: _columns.contains(c),
                  onSelected: (on) => setState(() {
                    if (on && _columns.length < 10) {
                      _columns.add(c);
                    } else if (!on && _columns.length > 3) {
                      _columns.remove(c);
                    }
                  }),
                ),
            ],
          ),
        ],
      ),
    );
  }
}
