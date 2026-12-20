import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/group_models.dart';
import '../../games/game_models.dart';
import '../../games/games_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../ledger/ledger_providers.dart' show groupPeopleProvider;
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../groups/group_widgets.dart';
import 'adult_confirm_sheet.dart';
import 'fun_badge.dart';
import 'game_style.dart';
import 'games_text.dart';
import 'lobby_screen.dart' show GuestDialog;

/// What the host chose on the setup page.
class OpenRoomRequest {
  const OpenRoomRequest({
    required this.level,
    required this.options,
    this.personIds = const [],
    this.guests = const [],
    this.name,
    this.invitePersonIds = const [],
  });

  final String level;
  final Map<String, Object?> options;

  /// The name the host gave the room; null for the default one.
  final String? name;

  /// Members of the group (person ids) the host invites.
  final List<String> invitePersonIds;

  /// The people of this phone that play, by person id.
  final List<String> personIds;

  /// Names (and bands) to add as guests once the room exists.
  final List<({String name, String band})> guests;
}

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

/// The level `adult` can be picked only when the server lists it as open.
bool levelSelectable(GameInfo info, String level) {
  if (!info.levels.contains(level)) return false;
  if (level == Levels.adult) {
    return info.lockedLevels != null && !info.lockedLevels!.contains(level);
  }
  return true;
}

/// Whether the level shows in the segmented control at all.
bool levelShown(GameInfo info, String level) =>
    info.levels.contains(level) ||
    (info.lockedLevels?.contains(level) ?? false) ||
    (level == Levels.adult && info.adultLocked);

/// The whole setup of a room on one page: players, level, the options of the
/// game, and the start bar. Pops an [OpenRoomRequest] or null.
class GameSetupScreen extends ConsumerStatefulWidget {
  const GameSetupScreen({
    required this.info,
    required this.groupId,
    this.homeRules = const {},
    this.adultConfirmed = true,
    this.mode,
    super.key,
  });

  final GameInfo info;
  final String groupId;

  /// Whether the account has confirmed its age; when not, picking the adult
  /// level asks for it first.
  final bool adultConfirmed;

  /// `level_rules` of the top of the home answer.
  final Map<String, List<String>> homeRules;

  /// The chance mode the tile chose.
  final String? mode;

  @override
  ConsumerState<GameSetupScreen> createState() => _GameSetupScreenState();
}

class _GameSetupScreenState extends ConsumerState<GameSetupScreen> {
  late String _level;
  late bool _adultOk = widget.adultConfirmed;
  int _rounds = 2;
  int _seconds = 60;
  String _balance = 'random';
  late String _mode;
  final Set<String> _columns = {..._esmColumnsDefault};

  // truth or dare
  int _tdRounds = 3;
  int _turnSeconds = 60;
  int _passes = 2;
  int _truthPoints = 1;
  int _darePoints = 2;

  /// People of this phone that are switched off.
  final Set<String> _off = {};
  final List<({String name, String band})> _guests = [];

  /// The optional name of the room (at most 40 characters).
  final _name = TextEditingController();

  /// Members of the group that are invited.
  final Set<String> _invite = {};

  GameInfo get _info => widget.info;
  String get _game => _info.game;

  @override
  void initState() {
    super.initState();
    _mode = widget.mode ?? ChanceView.chore;
    _level = _info.levels.contains(Levels.family)
        ? Levels.family
        : [
            for (final l in Levels.all)
              if (levelSelectable(_info, l)) l,
          ].firstOrNull ??
              Levels.family;
    if (_game == GameIds.esmFamil) {
      _rounds = 3;
      _seconds = 120;
    }
  }

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  List<Person> get _people =>
      ref.watch(myGamePeopleProvider(widget.groupId)).value ??
      const <Person>[];

  /// Active members of the group that can be invited: not this account,
  /// no dependents, no guests (those are not people of the group).
  List<Person> get _invitable => [
    for (final p in ref.watch(groupPeopleProvider).value ?? const <Person>[])
      if (p.isMember && !p.isMe && !p.isDeleted) p,
  ];

  /// What the room is called when the host gives no name: the game and the
  /// host.
  String _defaultName(AppLocalizations l10n) {
    final game = GameTiles.titleOf(l10n, _game, null, _mode);
    final me = ref
        .watch(groupPeopleProvider)
        .value
        ?.where((p) => p.isMe && !p.isDeleted)
        .firstOrNull;
    return me == null ? game : '$game • ${personName(l10n, me)}';
  }

  int _playerCount(List<Person> people) {
    final n =
        people.where((p) => !_off.contains(p.id)).length + _guests.length;
    // Nothing is loaded: the host plays alone, as the room starts with them.
    return people.isEmpty && _guests.isEmpty ? 1 : n;
  }

  Map<String, Object?> _options() => switch (_game) {
    GameIds.pantomime => {
      'rounds': _rounds,
      'seconds': _seconds,
      'balance': _balance,
    },
    GameIds.truthDare => {
      'rounds': _tdRounds,
      'turn_seconds': _turnSeconds,
      'passes': _passes,
      'truth_points': _truthPoints,
      'dare_points': _darePoints,
    },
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

  /// A rough length of the game, in minutes.
  int _minutes(int players) {
    final seconds = switch (_game) {
      GameIds.truthDare => players * _tdRounds * 25,
      GameIds.pantomime => _rounds * 2 * (_seconds + 20),
      GameIds.esmFamil => _rounds * (_seconds + 60),
      _ => 600,
    };
    final m = (seconds / 60).ceil();
    return m < 1 ? 1 : m;
  }

  int? get _roundCount => switch (_game) {
    GameIds.truthDare => _tdRounds,
    GameIds.pantomime || GameIds.esmFamil => _rounds,
    _ => null,
  };

  void _submit(List<Person> people) {
    Navigator.of(context).pop(
      OpenRoomRequest(
        level: _level,
        options: _options(),
        personIds: [
          for (final p in people)
            if (!_off.contains(p.id)) p.id,
        ],
        guests: [..._guests],
        name: _name.text.trim().isEmpty ? null : _name.text.trim(),
        invitePersonIds: [
          for (final p in _invitable)
            if (_invite.contains(p.id)) p.id,
        ],
      ),
    );
  }

  /// The adult level of an account that has not confirmed its age asks first;
  /// a cancelled sheet leaves the level as it was.
  Future<void> _pickLevel(String level) async {
    if (level == Levels.adult && !_adultOk) {
      if (!await confirmAdultAge(context) || !mounted) return;
      _adultOk = true;
    }
    setState(() => _level = level);
  }

  Future<void> _addGuest() async {
    final guest = await showDialog<({String name, String band})>(
      context: context,
      builder: (_) => const GuestDialog(),
    );
    if (guest == null || !mounted) return;
    setState(() => _guests.add(guest));
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final people = _people;
    final players = _playerCount(people);
    final rules = _level == Levels.ruthless
        ? (_info.levelRules[Levels.ruthless] ??
              widget.homeRules[Levels.ruthless] ??
              const <String>[])
        : const <String>[];
    final tile = GameTiles.of(_game, mode: _mode);
    final rounds = _roundCount;
    return Scaffold(
      key: const Key('game-setup'),
      body: Column(
        children: [
          Expanded(
            child: SafeArea(
              bottom: false,
              // One page, all of it built: a column, not a lazy list.
              child: SingleChildScrollView(
                padding: EdgeInsets.all(tokens.pageMargin),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    _hero(context, tile),
                    SizedBox(height: tokens.spaceMd),
                    _nameCard(context),
                    _playersCard(context, people),
                    _inviteCard(context),
                    _levelCard(context),
                    ..._optionCards(context),
                    if (rules.isNotEmpty) _rulesCard(context, rules),
                    SizedBox(height: tokens.spaceMd),
                  ],
                ),
              ),
            ),
          ),
          Container(
            decoration: BoxDecoration(
              color: scheme.surface,
              boxShadow: const [
                BoxShadow(blurRadius: 12, color: Color(0x14000000)),
              ],
            ),
            padding: EdgeInsets.fromLTRB(
              tokens.pageMargin,
              tokens.spaceSm,
              tokens.pageMargin,
              tokens.spaceSm,
            ),
            child: SafeArea(
              top: false,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    key: const Key('setup-summary'),
                    rounds == null
                        ? l10n.gamesResPlayers(players)
                        : l10n.gamesSetupSummary(
                            players,
                            rounds,
                            _minutes(players),
                          ),
                    style: AppTypography.bodyMd,
                  ),
                  const SizedBox(height: 8),
                  FilledButton.icon(
                    key: const Key('open-room-submit'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size.fromHeight(56),
                      backgroundColor: GameColors.brown,
                      shape: const StadiumBorder(),
                    ),
                    onPressed: () => _submit(people),
                    icon: const Icon(Icons.play_arrow_outlined),
                    label: Text(l10n.gamesStart),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _card(
    BuildContext context, {
    required IconData icon,
    required String title,
    String? subtitle,
    Widget? trailing,
    Widget? body,
    Key? key,
    Color? tint,
  }) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final tone = GamePalette.at(context, GamePalette.results);
    return Container(
      key: key,
      margin: EdgeInsets.only(bottom: tokens.spaceMd),
      padding: EdgeInsets.all(tokens.spaceMd),
      decoration: BoxDecoration(
        color: scheme.surface,
        borderRadius: BorderRadius.circular(28),
        boxShadow: const [BoxShadow(blurRadius: 10, color: Color(0x0F000000))],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Container(
                width: 44,
                height: 44,
                decoration: BoxDecoration(
                  color: tint ?? tone.accentSoft,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Icon(icon, color: tone.onAccentSoft),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title, style: AppTypography.titleMd),
                    if (subtitle != null)
                      Text(
                        subtitle,
                        style: AppTypography.bodySm.copyWith(
                          color: scheme.onSurfaceVariant,
                        ),
                      ),
                  ],
                ),
              ),
              if (trailing != null) Flexible(child: trailing),
            ],
          ),
          if (body != null) ...[const SizedBox(height: 12), body],
        ],
      ),
    );
  }

  Widget _hero(BuildContext context, String tile) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tone = GamePalette.at(context, GamePalette.results);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            const BackButton(),
            const Spacer(),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
              decoration: BoxDecoration(
                color: tone.accentSoft,
                borderRadius: BorderRadius.circular(16),
              ),
              child: _level == Levels.adult
                  ? FunBadge(label: l10n.gamesAdultBadge)
                  : Text(
                      levelName(l10n, _level),
                      style: AppTypography.labelLg.copyWith(
                        color: tone.onAccentSoft,
                      ),
                    ),
            ),
          ],
        ),
        Row(
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(24),
              child: SizedBox.square(
                key: const Key('setup-hero-tile'),
                dimension: 96,
                child: TileImage(tile),
              ),
            ),
            const SizedBox(width: 16),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    GameTiles.titleOf(l10n, _game, null, _mode),
                    key: const Key('setup-title'),
                    style: AppTypography.headlineLg,
                  ),
                  Text(
                    GameTiles.ruleOf(l10n, _game, null, _mode),
                    key: const Key('setup-rule'),
                    style: AppTypography.bodyMd.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _playersCard(BuildContext context, List<Person> people) {
    final l10n = AppLocalizations.of(context);
    final selected = _playerCount(people);
    final tone = GamePalette.at(context, GamePalette.results);
    return _card(
      context,
      key: const Key('setup-players'),
      icon: Icons.groups_outlined,
      title: l10n.gamesPlayersTitle,
      trailing: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        decoration: BoxDecoration(
          color: tone.accentSoft,
          borderRadius: BorderRadius.circular(16),
        ),
        child: Text(
          l10n.gamesSetupSelected(selected),
          key: const Key('setup-selected'),
          style: AppTypography.labelLg.copyWith(color: tone.onAccentSoft),
        ),
      ),
      body: Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          for (final p in people)
            _PersonChip(
              key: Key('setup-person-${p.id}'),
              name: personName(l10n, p),
              selected: !_off.contains(p.id),
              onTap: () => setState(
                () => _off.contains(p.id) ? _off.remove(p.id) : _off.add(p.id),
              ),
            ),
          for (final (i, g) in _guests.indexed)
            _PersonChip(
              key: Key('setup-guest-$i'),
              name: g.name,
              selected: true,
              onTap: () => setState(() => _guests.removeAt(i)),
            ),
          ActionChip(
            key: const Key('setup-add-guest'),
            label: Text(l10n.gamesSetupGuest),
            onPressed: _addGuest,
          ),
        ],
      ),
    );
  }

  Widget _nameCard(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return _card(
      context,
      key: const Key('setup-name'),
      icon: Icons.edit_outlined,
      title: l10n.uxGamesRoomNameLabel,
      body: TextField(
        key: const Key('setup-name-field'),
        controller: _name,
        maxLength: 40,
        textInputAction: TextInputAction.done,
        decoration: InputDecoration(hintText: _defaultName(l10n)),
      ),
    );
  }

  Widget _inviteCard(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final members = _invitable;
    return _card(
      context,
      key: const Key('setup-invite'),
      icon: Icons.group_add_outlined,
      title: l10n.uxGamesInviteTitle,
      subtitle: members.isEmpty ? l10n.uxGamesInviteNone : l10n.uxGamesInviteHint,
      body: members.isEmpty
          ? null
          // A Material of its own: the card behind has a colour, which would
          // hide the ink of the tiles.
          : Material(
              color: Colors.transparent,
              child: Column(
                children: [
                  for (final p in members)
                    CheckboxListTile(
                      key: Key('invite-${p.id}'),
                      contentPadding: EdgeInsets.zero,
                      controlAffinity: ListTileControlAffinity.leading,
                      value: _invite.contains(p.id),
                      title: Text(personName(l10n, p)),
                      onChanged: (on) => setState(
                        () => (on ?? false)
                            ? _invite.add(p.id)
                            : _invite.remove(p.id),
                      ),
                    ),
                ],
              ),
            ),
    );
  }

  Widget _levelCard(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return _card(
      context,
      key: const Key('setup-level'),
      icon: Icons.local_fire_department_outlined,
      tint: GameColors.peach,
      title: l10n.gamesSetupLevel,
      body: Container(
        padding: const EdgeInsets.all(4),
        decoration: BoxDecoration(
          color: scheme.surfaceContainer,
          borderRadius: BorderRadius.circular(28),
        ),
        child: Row(
          children: [
            for (final level in Levels.all)
              if (levelShown(_info, level))
                Expanded(child: _levelSegment(context, level)),
          ],
        ),
      ),
    );
  }

  Widget _levelSegment(BuildContext context, String level) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final ok = levelSelectable(_info, level);
    final on = ok && _level == level;
    return InkWell(
      key: Key('opt-level-$level'),
      borderRadius: BorderRadius.circular(24),
      onTap: ok ? () => _pickLevel(level) : null,
      child: Container(
        constraints: const BoxConstraints(minHeight: 52),
        alignment: Alignment.center,
        padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
        decoration: BoxDecoration(
          color: on
              ? GamePalette.at(context, GamePalette.results).accentSoft
              : null,
          borderRadius: BorderRadius.circular(24),
        ),
        child: ok
            ? (level == Levels.adult
                  ? FittedBox(
                      fit: BoxFit.scaleDown,
                      child: FunBadge(
                        key: const Key('level-spicy-badge'),
                        label: l10n.gamesAdultBadge,
                        compact: true,
                      ),
                    )
                  : Text(
                      levelName(l10n, level),
                      style: AppTypography.labelLg,
                      textAlign: TextAlign.center,
                    ))
            : FittedBox(
                fit: BoxFit.scaleDown,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (level == Levels.adult)
                          FunBadge(
                            key: const Key('level-spicy-badge'),
                            label: l10n.gamesAdultBadge,
                            locked: true,
                            compact: true,
                          )
                        else ...[
                          Text(
                            levelName(l10n, level),
                            style: AppTypography.labelLg.copyWith(
                              color: scheme.outline,
                            ),
                          ),
                          Icon(
                            Icons.lock_outline,
                            size: 14,
                            color: scheme.outline,
                          ),
                        ],
                      ],
                    ),
                    Text(
                      l10n.gamesTileSoon,
                      style: AppTypography.bodySm.copyWith(
                        fontSize: 11,
                        color: scheme.outline,
                      ),
                    ),
                  ],
                ),
              ),
      ),
    );
  }

  List<Widget> _optionCards(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    switch (_game) {
      case GameIds.truthDare:
        return [
          _card(
            context,
            icon: Icons.autorenew,
            tint: const Color(0xFFCDE9EE),
            title: l10n.gamesOptRounds,
            body: Align(
              alignment: AlignmentDirectional.centerEnd,
              child: _Stepper(
                name: 'rounds',
                value: _tdRounds,
                min: 1,
                max: 10,
                onChanged: (v) => setState(() => _tdRounds = v),
              ),
            ),
          ),
          _card(
            context,
            icon: Icons.timer_outlined,
            title: l10n.gamesSetupTurnTime,
            body: Row(
              children: [
                for (final s in const [30, 60, 90, 0])
                  Expanded(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 3),
                      child: _Pill(
                        key: Key('opt-turn-seconds-$s'),
                        label: s == 0
                            ? l10n.gamesSetupNoTimer
                            : l10n.gamesSetupSeconds(s),
                        selected: _turnSeconds == s,
                        onTap: () => setState(() => _turnSeconds = s),
                      ),
                    ),
                  ),
              ],
            ),
          ),
          _card(
            context,
            icon: Icons.skip_next_outlined,
            tint: GameColors.peach,
            title: l10n.gamesSetupPasses,
            subtitle: l10n.gamesSetupPassesPer(_passes),
            body: Align(
              alignment: AlignmentDirectional.centerEnd,
              child: _Stepper(
                name: 'passes',
                value: _passes,
                min: 0,
                max: 5,
                onChanged: (v) => setState(() => _passes = v),
              ),
            ),
          ),
          _card(
            context,
            icon: Icons.emoji_events_outlined,
            tint: const Color(0xFFCDE9EE),
            title: l10n.gamesSetupPoints,
            body: Column(
              children: [
                _pointsRow(
                  l10n.gamesSetupTruthPoints,
                  'truth-points',
                  _truthPoints,
                  (v) => setState(() => _truthPoints = v),
                ),
                const SizedBox(height: 8),
                _pointsRow(
                  l10n.gamesSetupDarePoints,
                  'dare-points',
                  _darePoints,
                  (v) => setState(() => _darePoints = v),
                ),
              ],
            ),
          ),
        ];
      case GameIds.pantomime:
        return [
          _choiceCard<int>(
            context,
            icon: Icons.autorenew,
            title: l10n.gamesOptRounds,
            name: 'rounds',
            values: const [1, 2, 3, 4, 5],
            selected: _rounds,
            label: digits,
            onPick: (v) => setState(() => _rounds = v),
          ),
          _choiceCard<int>(
            context,
            icon: Icons.timer_outlined,
            title: l10n.gamesOptSeconds,
            name: 'seconds',
            values: const [30, 45, 60, 90, 120, 180],
            selected: _seconds,
            label: digits,
            onPick: (v) => setState(() => _seconds = v),
          ),
          _choiceCard<String>(
            context,
            icon: Icons.groups_outlined,
            title: l10n.gamesOptBalance,
            name: 'balance',
            values: const ['random', 'keep'],
            selected: _balance,
            label: (v) =>
                v == 'keep' ? l10n.gamesBalanceKeep : l10n.gamesBalanceRandom,
            onPick: (v) => setState(() => _balance = v),
          ),
        ];
      case GameIds.esmFamil:
        return [
          _choiceCard<int>(
            context,
            icon: Icons.autorenew,
            title: l10n.gamesOptRounds,
            name: 'rounds',
            values: const [1, 2, 3, 5, 10],
            selected: _rounds,
            label: digits,
            onPick: (v) => setState(() => _rounds = v),
          ),
          _choiceCard<int>(
            context,
            icon: Icons.timer_outlined,
            title: l10n.gamesOptSeconds,
            name: 'seconds',
            values: const [60, 90, 120, 180, 300],
            selected: _seconds,
            label: digits,
            onPick: (v) => setState(() => _seconds = v),
          ),
          _card(
            context,
            icon: Icons.view_column_outlined,
            title: l10n.gamesOptColumns,
            body: Wrap(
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
          ),
        ];
      default:
        return const [];
    }
  }

  Widget _pointsRow(
    String label,
    String name,
    int value,
    void Function(int) onChanged,
  ) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      decoration: BoxDecoration(
        color: scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(20),
      ),
      child: Row(
        children: [
          Text(label, style: AppTypography.bodyMd),
          const Spacer(),
          _Stepper(name: name, value: value, min: 1, max: 5, onChanged: onChanged),
        ],
      ),
    );
  }

  Widget _choiceCard<T>(
    BuildContext context, {
    required IconData icon,
    required String title,
    required String name,
    required List<T> values,
    required T selected,
    required String Function(T) label,
    required void Function(T) onPick,
    String? hint,
  }) {
    final scheme = Theme.of(context).colorScheme;
    return _card(
      context,
      icon: icon,
      title: title,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final v in values)
                _Pill(
                  key: Key('opt-$name-$v'),
                  label: label(v),
                  selected: v == selected,
                  onTap: () => onPick(v),
                ),
            ],
          ),
          if (hint != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                hint,
                key: const Key('opt-mode-hint'),
                style: AppTypography.bodySm.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _rulesCard(BuildContext context, List<String> rules) {
    final l10n = AppLocalizations.of(context);
    return Container(
      key: const Key('setup-rules'),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFFFFF1D6),
        borderRadius: BorderRadius.circular(24),
        border: Border.all(color: const Color(0xFFF2C46D)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.warning_amber_rounded, color: Color(0xFF9A5B00)),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  l10n.gamesSetupRules,
                  style: AppTypography.titleMd.copyWith(
                    color: const Color(0xFF5E3700),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          for (final r in rules)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(
                '• $r',
                style: AppTypography.bodyMd.copyWith(
                  color: const Color(0xFF5E3700),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// A member or a guest as a chip: emerald with a check when selected.
class _PersonChip extends StatelessWidget {
  const _PersonChip({
    required this.name,
    required this.selected,
    required this.onTap,
    super.key,
  });

  final String name;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tone = GamePalette.at(context, GamePalette.results);
    return Semantics(
      button: true,
      selected: selected,
      label: name,
      child: InkWell(
        borderRadius: BorderRadius.circular(28),
        onTap: onTap,
        child: ExcludeSemantics(
          child: Container(
            constraints: const BoxConstraints(minHeight: 48),
            padding: const EdgeInsets.fromLTRB(14, 4, 6, 4),
            decoration: BoxDecoration(
              color: selected ? tone.accentSoft : scheme.surfaceContainer,
              borderRadius: BorderRadius.circular(28),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (selected)
                  Icon(Icons.check, size: 18, color: tone.onAccentSoft),
                const SizedBox(width: 6),
                Text(name, style: AppTypography.titleMd),
                const SizedBox(width: 8),
                CircleAvatar(
                  radius: 16,
                  backgroundColor: selected ? tone.ink : GameColors.peach,
                  child: Text(
                    name.isEmpty ? '' : String.fromCharCode(name.runes.first),
                    style: AppTypography.labelLg.copyWith(
                      color: selected ? tone.onInk : GameColors.brown,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// A single choice in a row of pills: the soft accent when selected.
class _Pill extends StatelessWidget {
  const _Pill({
    required this.label,
    required this.selected,
    required this.onTap,
    super.key,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Semantics(
      button: true,
      selected: selected,
      child: InkWell(
        borderRadius: BorderRadius.circular(28),
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 48, minWidth: 48),
          alignment: Alignment.center,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(
            color: selected
                ? GamePalette.at(context, GamePalette.results).accentSoft
                : scheme.surfaceContainer,
            borderRadius: BorderRadius.circular(28),
          ),
          child: Text(
            label,
            textAlign: TextAlign.center,
            style: AppTypography.labelLg.copyWith(
              color: selected
                  ? GamePalette.at(context, GamePalette.results).onAccentSoft
                  : null,
            ),
          ),
        ),
      ),
    );
  }
}

/// A minus, the number, a plus.
class _Stepper extends StatelessWidget {
  const _Stepper({
    required this.name,
    required this.value,
    required this.min,
    required this.max,
    required this.onChanged,
  });

  final String name;
  final int value;
  final int min;
  final int max;
  final void Function(int) onChanged;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(28),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          IconButton.filled(
            key: Key('opt-$name-inc'),
            style: IconButton.styleFrom(
              backgroundColor: GameColors.brown,
              minimumSize: const Size(44, 44),
              padding: EdgeInsets.zero,
            ),
            onPressed: value < max ? () => onChanged(value + 1) : null,
            icon: const Icon(Icons.add),
          ),
          SizedBox(
            width: 32,
            child: Text(
              digits(value),
              key: Key('opt-$name-value-text'),
              textAlign: TextAlign.center,
              style: AppTypography.titleMd,
            ),
          ),
          IconButton.filled(
            key: Key('opt-$name-dec'),
            style: IconButton.styleFrom(
              backgroundColor: Colors.white,
              foregroundColor: GameColors.brown,
              minimumSize: const Size(44, 44),
              padding: EdgeInsets.zero,
            ),
            onPressed: value > min ? () => onChanged(value - 1) : null,
            icon: const Icon(Icons.remove),
          ),
        ],
      ),
    );
  }
}
