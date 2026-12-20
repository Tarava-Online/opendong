/// Wire models of `contract/games.md` (party games, ADR-0016).
///
/// Parsing is forgiving on purpose: unknown fields are ignored, an unknown
/// game becomes [UnknownGameView] and an unknown phase stays a plain string
/// that the screens show as "waiting".
///
/// They hold names and secrets of a game: no `toString`, and nothing of them
/// is ever written to disk.
library;

/// The games this build has a screen for.
abstract final class GameIds {
  static const pantomime = 'pantomime';
  static const truthDare = 'truth_dare';
  static const esmFamil = 'esm_famil';
  static const chance = 'chance';

  static const known = {pantomime, truthDare, esmFamil, chance};
}

/// The bands of a player (section 1 of the contract).
abstract final class Bands {
  static const adult = 'adult';
  static const teen = 'teen';
  static const child = 'child';
  static const small = 'small';

  /// What a dependent can choose, in the order shown.
  static const choices = [adult, teen, child, small];
}

/// `Room.status`.
abstract final class RoomStatus {
  static const lobby = 'lobby';
  static const playing = 'playing';
  static const finished = 'finished';
}

Map<String, Object?> _map(Object? value) =>
    value is Map ? Map<String, Object?>.from(value) : const {};

List<Object?> _list(Object? value) => value is List ? value : const [];

String? _str(Object? value) => value is String ? value : null;

int _int(Object? value, [int fallback = 0]) =>
    value is num ? value.toInt() : fallback;

bool _bool(Object? value, [bool fallback = false]) =>
    value is bool ? value : fallback;

List<String> _strings(Object? value) => [
  for (final item in _list(value))
    if (item is String) item,
];

/// The levels of a room, from mild to strong.
abstract final class Levels {
  static const family = 'family';
  static const friends = 'friends';
  static const ruthless = 'ruthless';
  static const adult = 'adult';

  static const all = [family, friends, ruthless, adult];

  /// Levels that follow the rules of `friends` (adults only, consent).
  static const strong = {friends, ruthless, adult};
}

Map<String, List<String>> _levelRules(Object? raw) => {
  for (final e in _map(raw).entries)
    if (e.value is List) e.key: _strings(e.value),
};

/// One entry of `GET /` `games`.
class GameInfo {
  const GameInfo({
    required this.game,
    required this.levels,
    required this.minPlayers,
    required this.maxPlayers,
    this.lockedLevels,
    this.levelRules = const {},
  });

  factory GameInfo.fromJson(Map<String, Object?> json) => GameInfo(
    game: _str(json['game']) ?? '',
    levels: _strings(json['levels']),
    minPlayers: _int(json['min_players']),
    maxPlayers: _int(json['max_players']),
    lockedLevels: json['locked_levels'] is List
        ? _strings(json['locked_levels'])
        : null,
    levelRules: _levelRules(json['level_rules']),
  );

  final String game;
  final List<String> levels;
  final int minPlayers;
  final int maxPlayers;

  /// Levels the engine supports but the server cannot open (adult without a
  /// pack). Null from a server that does not tell.
  final List<String>? lockedLevels;

  /// Rules to show before a level starts, by level.
  final Map<String, List<String>> levelRules;

  bool get known => GameIds.known.contains(game);

  /// Whether the spicy badge shows on the tile. Against a server that sends no
  /// `locked_levels` the two games that have an adult level show it.
  bool get adultLocked =>
      lockedLevels?.contains(Levels.adult) ??
      (game == GameIds.truthDare || game == GameIds.pantomime);
}

/// `GET /`.
class GamesHome {
  const GamesHome({
    required this.canOpen,
    required this.games,
    this.levelRules = const {},
    this.falIraj = FalIrajState.unavailable,
    this.adultConfirmed,
  });

  factory GamesHome.fromJson(Map<String, Object?> json) => GamesHome(
    falIraj: FalIrajState.parse(json['fal_iraj']),
    adultConfirmed: json['adult_confirmed'] is bool
        ? json['adult_confirmed']! as bool
        : null,
    canOpen: _bool(json['can_open']),
    games: [
      for (final item in _list(json['games']))
        if (item is Map) GameInfo.fromJson(Map<String, Object?>.from(item)),
    ],
    levelRules: _levelRules(json['level_rules']),
  );

  final bool canOpen;
  final List<GameInfo> games;

  /// `level_rules` at the top of the answer, if the server puts them there.
  final Map<String, List<String>> levelRules;

  /// `fal_iraj` of the catalog; a server that does not send it: unavailable.
  final FalIrajState falIraj;

  /// `adult_confirmed`: this account said it is of age. Null from a server
  /// that does not know the confirmation (then nothing asks for it).
  final bool? adultConfirmed;

  /// Whether the adult level or fal must ask for the confirmation first.
  bool get needsAdultConfirmation => adultConfirmed == false;
}

/// Whether the adult fal (Iraj Mirza) may be opened: the catalog's `fal_iraj`.
/// `confirm`: allowed, once the account has confirmed its age.
enum FalIrajState {
  open,
  confirm,
  locked,
  unavailable;

  static FalIrajState parse(Object? raw) => switch (raw) {
    'open' => open,
    'confirm' => confirm,
    'locked' => locked,
    _ => unavailable,
  };
}

/// `progress` of every view (server spec section 4). Every part may be null.
class GameProgress {
  const GameProgress({
    this.round,
    this.rounds,
    this.turnsDone,
    this.turnsLeft,
    this.deadline,
  });

  static GameProgress? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    int? n(String key) => json[key] is num ? (json[key]! as num).toInt() : null;
    return GameProgress(
      round: n('round'),
      rounds: n('rounds'),
      turnsDone: n('turns_done'),
      turnsLeft: n('turns_left'),
      deadline: n('deadline'),
    );
  }

  final int? round;
  final int? rounds;
  final int? turnsDone;
  final int? turnsLeft;
  final int? deadline;
}

/// One line of a player's breakdown: `count` times worth `points`.
class ResultPart {
  const ResultPart({required this.key, required this.count, this.points});

  final String key;
  final int count;
  final int? points;
}

/// One entry of `results` of a finished view.
class PlayerResult {
  const PlayerResult({
    required this.playerId,
    required this.score,
    required this.rank,
    required this.stats,
    required this.parts,
  });

  static PlayerResult? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    final id = _str(json['player_id']);
    if (id == null) return null;
    return PlayerResult(
      playerId: id,
      score: _int(json['score']),
      rank: _int(json['rank']),
      stats: {
        for (final e in _map(json['stats']).entries)
          if (e.value is num) e.key: (e.value! as num).toInt(),
      },
      parts: [
        for (final p in _list(json['parts']))
          if (p is Map && p['key'] is String)
            ResultPart(
              key: p['key']! as String,
              count: _int(p['count']),
              points: p['points'] is num ? (p['points']! as num).toInt() : null,
            ),
      ],
    );
  }

  final String playerId;
  final int score;
  final int rank;
  final Map<String, int> stats;
  final List<ResultPart> parts;
}

/// One entry of `awards` of a finished view.
class GameAward {
  const GameAward({required this.key, required this.playerId, this.value});

  static GameAward? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    final key = _str(json['key']);
    final id = _str(json['player_id']);
    if (key == null || id == null) return null;
    return GameAward(
      key: key,
      playerId: id,
      value: json['value'] is num ? (json['value']! as num).toInt() : null,
    );
  }

  final String key;
  final String playerId;
  final int? value;
}

List<PlayerResult>? _results(Object? raw) => raw is List
    ? [for (final r in raw) ?PlayerResult.fromJson(r)]
    : null;

List<GameAward> _awards(Object? raw) => [
  for (final a in _list(raw)) ?GameAward.fromJson(a),
];

String? _nonEmpty(String? value) =>
    value == null || value.trim().isEmpty ? null : value.trim();

/// `RoomSummary`.
class RoomSummary {
  const RoomSummary({
    required this.id,
    required this.game,
    required this.level,
    required this.status,
    required this.hostId,
    required this.playerCount,
    required this.joined,
    this.mode,
    this.options = const {},
    this.name,
    this.invited = false,
    this.hostName = '',
  });

  factory RoomSummary.fromJson(Map<String, Object?> json) => RoomSummary(
    mode: _str(json['mode']) ?? _str(_map(json['options'])['mode']),
    options: _map(json['options']),
    name: _nonEmpty(_str(json['name'])),
    invited: _bool(json['invited']),
    hostName: _str(json['host_name']) ?? '',
    id: json['id']! as String,
    game: _str(json['game']) ?? '',
    level: _str(json['level']) ?? '',
    status: _str(json['status']) ?? RoomStatus.lobby,
    hostId: _str(json['host_id']) ?? '',
    playerCount: _int(json['player_count']),
    joined: _bool(json['joined']),
  );

  final String id;
  final String game;
  final String level;
  final String status;
  final String hostId;
  final int playerCount;
  final bool joined;

  /// The options of the room (`mode` for the chance game); `{}` from an older
  /// server.
  final Map<String, Object?> options;

  /// The name the host gave the room; null when there is none.
  final String? name;

  /// This account was invited to the room by its host.
  final bool invited;

  /// The name of the host; empty from an older server.
  final String hostName;

  /// The mode of a chance room, when the server's list tells it (a top-level
  /// `mode` or `options.mode`); null otherwise.
  final String? mode;

  bool get known => GameIds.known.contains(game);
}

/// One entry of `Room.players`.
class RoomPlayer {
  const RoomPlayer({
    required this.id,
    required this.name,
    required this.dependent,
    required this.guest,
    required this.band,
    required this.nokhodi,
    required this.driver,
    required this.team,
    required this.score,
    required this.left,
  });

  factory RoomPlayer.fromJson(Map<String, Object?> json) => RoomPlayer(
    id: json['id']! as String,
    name: _str(json['name']) ?? '',
    dependent: _bool(json['dependent']),
    band: _str(json['band']) ?? Bands.adult,
    nokhodi: _bool(json['nokhodi']),
    guest: _bool(json['guest']),
    driver: _bool(json['driver']),
    team: json['team'] is num ? (json['team']! as num).toInt() : null,
    score: _int(json['score']),
    left: _bool(json['left']),
  );

  final String id;
  final String name;
  final bool dependent;

  /// A name in this room only, played for by the phone that added it.
  final bool guest;

  /// One of [Bands]; an unknown value is kept as it came.
  final String band;
  final bool nokhodi;

  /// Drives home: the dice let them choose someone more often.
  final bool driver;

  /// 0, 1 or null.
  final int? team;
  final int score;
  final bool left;

  bool get isAdult => band == Bands.adult;

  /// Their sips are juice or soda.
  bool get softDrinks => driver || !isAdult;
}

/// `view.vote`, also `chance` `ratings` use the same names.
class VoteInfo {
  const VoteInfo({
    required this.yes,
    required this.no,
    required this.voters,
    required this.mine,
  });

  factory VoteInfo.fromJson(Object? raw) {
    final json = _map(raw);
    final voters = json['voters'];
    return VoteInfo(
      yes: _int(json['yes']),
      no: _int(json['no']),
      voters: voters is List ? voters.length : _int(voters),
      mine: {
        for (final e in _map(json['mine']).entries)
          if (e.value is bool) e.key: e.value! as bool,
      },
    );
  }

  static const empty = VoteInfo(yes: 0, no: 0, voters: 0, mine: {});

  final int yes;
  final int no;
  final int voters;

  /// The votes already cast by the players of this phone, by player id.
  final Map<String, bool> mine;
}

/// `secret` of the pantomime view.
class Secret {
  const Secret({
    required this.playerId,
    required this.text,
    required this.category,
  });

  static Secret? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    final text = _str(json['text']);
    final playerId = _str(json['player_id']);
    if (text == null || playerId == null) return null;
    return Secret(
      playerId: playerId,
      text: text,
      category: _str(json['category']),
    );
  }

  final String playerId;
  final String text;
  final String? category;
}

/// What a phone may see of the game state. [phase] is kept as a string: the
/// server may add phases later.
sealed class GameView {
  const GameView(
    this.phase, {
    this.progress,
    this.results,
    this.awards = const [],
  });

  final String phase;

  /// Round, turns and deadline for the header; null from an old server.
  final GameProgress? progress;

  /// The breakdown per player of a finished game; null from an old server.
  final List<PlayerResult>? results;
  final List<GameAward> awards;

  static GameView? parse(String game, Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    return switch (game) {
      GameIds.pantomime => PantomimeView.fromJson(json),
      GameIds.truthDare => TruthDareView.fromJson(json),
      GameIds.esmFamil => EsmFamilView.fromJson(json),
      GameIds.chance => ChanceView.fromJson(json),
      _ => UnknownGameView(_str(json['phase']) ?? ''),
    };
  }
}

/// A game this build does not know: the screen says "update the app".
class UnknownGameView extends GameView {
  const UnknownGameView(super.phase);
}

/// One category the actor may pick, with the levels that are left in it.
class PantomimeChoice {
  const PantomimeChoice({required this.category, required this.levels});

  static PantomimeChoice? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    final category = _str(json['category']);
    final levels = [
      for (final l in _list(json['levels']))
        if (levelPoints.containsKey(l)) l! as String,
    ];
    if (category == null || levels.isEmpty) return null;
    return PantomimeChoice(category: category, levels: levels);
  }

  /// The points of each level (contract section 4.1).
  static const levelPoints = {'easy': 10, 'medium': 20, 'hard': 30};

  final String category;
  final List<String> levels;
}

/// `last` of the pantomime view.
class PantomimeLast {
  const PantomimeLast({
    required this.team,
    required this.actorId,
    required this.word,
    required this.outcome,
    this.points = 0,
  });

  static PantomimeLast? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    return PantomimeLast(
      team: json['team'] is num ? (json['team']! as num).toInt() : null,
      actorId: _str(json['actor_id']),
      word: _str(json['word']),
      outcome: _str(json['outcome']) ?? '',
      points: _int(json['points']),
    );
  }

  final int? team;
  final String? actorId;
  final String? word;

  /// What the word was worth, whatever the outcome.
  final int points;

  /// `correct`, `foul`, `timeout` or `cancelled`; others are kept.
  final String outcome;
}

class PantomimeView extends GameView {
  const PantomimeView({
    required String phase,
    required this.round,
    required this.rounds,
    required this.team,
    required this.actorId,
    required this.secret,
    required this.teamScores,
    required this.wordsDone,
    required this.word,
    required this.objection,
    required this.objectionsLeft,
    required this.vote,
    required this.last,
    this.choices = const [],
    this.category,
    this.points,
    GameProgress? progress,
    List<PlayerResult>? results,
    List<GameAward> awards = const [],
  }) : super(phase, progress: progress, results: results, awards: awards);

  factory PantomimeView.fromJson(Map<String, Object?> json) {
    int score(List<Object?> list, int i) =>
        i < list.length ? _int(list[i]) : 0;
    int left(List<Object?> list, int i) =>
        i < list.length ? _int(list[i], 1) : 1;
    final scores = _list(json['team_scores']);
    final lefts = _list(json['objections_left']);
    return PantomimeView(
      phase: _str(json['phase']) ?? '',
      round: _int(json['round'], 1),
      rounds: _int(json['rounds'], 1),
      team: json['team'] is num ? (json['team']! as num).toInt() : null,
      actorId: _str(json['actor_id']),
      secret: Secret.fromJson(json['secret']),
      teamScores: [score(scores, 0), score(scores, 1)],
      wordsDone: _int(json['words_done']),
      word: _str(json['word']),
      objection: json['objection'] != null && json['objection'] != false,
      objectionsLeft: [left(lefts, 0), left(lefts, 1)],
      vote: VoteInfo.fromJson(json['vote']),
      last: PantomimeLast.fromJson(json['last']),
      choices: [
        for (final c in _list(json['choices'])) ?PantomimeChoice.fromJson(c),
      ],
      category: _str(json['category']),
      points: json['points'] is num ? (json['points']! as num).toInt() : null,
      progress: GameProgress.fromJson(json['progress']),
      results: _results(json['results']),
      awards: _awards(json['awards']),
    );
  }

  static const ready = 'ready';
  static const acting = 'acting';
  static const result = 'result';
  static const voting = 'vote';
  static const finished = 'finished';

  final int round;
  final int rounds;

  /// The team that acts (0 or 1).
  final int? team;
  final String? actorId;
  final Secret? secret;
  final List<int> teamScores;
  final int wordsDone;

  /// Null until the turn result shows it.
  final String? word;

  /// An objection of this turn is open.
  final bool objection;
  final List<int> objectionsLeft;
  final VoteInfo vote;
  final PantomimeLast? last;

  /// What the actor may pick; empty on every other phone.
  final List<PantomimeChoice> choices;

  /// The category and the points of the word that is played now.
  final String? category;
  final int? points;
}

class TruthCard {
  const TruthCard({
    required this.id,
    required this.kind,
    required this.text,
    this.otherId,
  });

  static TruthCard? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final json = Map<String, Object?>.from(raw);
    return TruthCard(
      id: _str(json['id']) ?? '',
      kind: _str(json['kind']) ?? '',
      text: _str(json['text']) ?? '',
      otherId: _str(json['other_id']),
    );
  }

  final String id;

  /// `truth` or `dare`.
  final String kind;

  /// May hold [placeholder], where the name of [otherId] goes.
  final String text;
  final String? otherId;

  static const placeholder = '{b}';

  String textWith(String name) => text.replaceAll(placeholder, name);
}

/// The hold of a dare: `{until, used, can_hold}`. A server before holds sends
/// none, which reads as "cannot hold, nothing running".
class TruthHold {
  const TruthHold({this.until, this.used = false, this.canHold = false});

  factory TruthHold.fromJson(Object? raw) {
    if (raw is! Map) return none;
    final until = raw['until'];
    return TruthHold(
      until: until is num ? until.toInt() : null,
      used: raw['used'] == true,
      canHold: raw['can_hold'] == true,
    );
  }

  static const none = TruthHold();

  /// The end of the running hold (server time, ms), or null.
  final int? until;
  final bool used;
  final bool canHold;

  /// True while a hold runs at [now] (server time, ms).
  bool runningAt(int now) => until != null && until! > now;
}

class TruthDareView extends GameView {
  const TruthDareView({
    required String phase,
    required this.playerId,
    required this.card,
    required this.cardsLeft,
    required this.passesLeft,
    required this.vote,
    this.hold = TruthHold.none,
    this.freeSkip = false,
    GameProgress? progress,
    List<PlayerResult>? results,
    List<GameAward> awards = const [],
  }) : super(phase, progress: progress, results: results, awards: awards);

  factory TruthDareView.fromJson(Map<String, Object?> json) => TruthDareView(
    phase: _str(json['phase']) ?? '',
    playerId: _str(json['player_id']),
    card: TruthCard.fromJson(json['card']),
    cardsLeft: _int(json['cards_left']),
    passesLeft: _int(json['passes_left']),
    vote: VoteInfo.fromJson(json['vote']),
    hold: TruthHold.fromJson(json['hold']),
    freeSkip: json['free_skip'] == true,
    progress: GameProgress.fromJson(json['progress']),
    results: _results(json['results']),
    awards: _awards(json['awards']),
  );

  static const choose = 'choose';
  static const cardPhase = 'card';
  static const voting = 'vote';
  static const finished = 'finished';

  /// The player whose turn it is.
  final String? playerId;
  final TruthCard? card;
  final int cardsLeft;
  final int passesLeft;
  final VoteInfo vote;
  final TruthHold hold;

  /// A skip costs nothing at this level (ruthless): no pass is used, no point lost.
  final bool freeSkip;
}

/// One cell of the check sheet.
class SheetCell {
  const SheetCell({
    required this.text,
    required this.points,
    required this.rejected,
    required this.votesAgainst,
  });

  factory SheetCell.fromJson(Object? raw) {
    final json = _map(raw);
    return SheetCell(
      text: _str(json['text']) ?? '',
      points: _int(json['points']),
      rejected: _bool(json['rejected']),
      votesAgainst: _int(json['votes_against']),
    );
  }

  final String text;
  final int points;
  final bool rejected;
  final int votesAgainst;
}

class SheetRow {
  const SheetRow({required this.playerId, required this.answers});

  final String playerId;
  final Map<String, SheetCell> answers;
}

class EsmFamilView extends GameView {
  const EsmFamilView({
    required String phase,
    required this.round,
    required this.rounds,
    required this.letter,
    required this.columns,
    required this.submitted,
    required this.myAnswers,
    required this.sheet,
    GameProgress? progress,
    List<PlayerResult>? results,
    List<GameAward> awards = const [],
  }) : super(phase, progress: progress, results: results, awards: awards);

  factory EsmFamilView.fromJson(Map<String, Object?> json) {
    final mine = <String, Map<String, String>>{};
    _map(json['my_answers']).forEach((player, answers) {
      mine[player] = {
        for (final e in _map(answers).entries)
          if (e.value is String) e.key: e.value! as String,
      };
    });
    final sheet = json['sheet'];
    return EsmFamilView(
      phase: _str(json['phase']) ?? '',
      round: _int(json['round'], 1),
      rounds: _int(json['rounds'], 1),
      letter: _str(json['letter']) ?? '',
      columns: _strings(json['columns']),
      submitted: _strings(json['submitted']),
      myAnswers: mine,
      sheet: sheet is List
          ? [
              for (final row in sheet)
                if (row is Map && row['player_id'] is String)
                  SheetRow(
                    playerId: row['player_id']! as String,
                    answers: {
                      for (final e in _map(row['answers']).entries)
                        e.key: SheetCell.fromJson(e.value),
                    },
                  ),
            ]
          : null,
      progress: GameProgress.fromJson(json['progress']),
      results: _results(json['results']),
      awards: _awards(json['awards']),
    );
  }

  static const write = 'write';
  static const check = 'check';
  static const finished = 'finished';

  final int round;
  final int rounds;
  final String letter;
  final List<String> columns;
  final List<String> submitted;
  final Map<String, Map<String, String>> myAnswers;

  /// Null in `write`.
  final List<SheetRow>? sheet;
}

class ChanceWeight {
  const ChanceWeight({required this.playerId, required this.weight});

  final String playerId;
  final int weight;
}

class ChanceHistory {
  const ChanceHistory({required this.playerId, this.text, this.face});

  final String? playerId;
  final String? text;
  final int? face;
}

class ChanceView extends GameView {
  const ChanceView({
    required String phase,
    required this.mode,
    required this.cardText,
    required this.weights,
    required this.pickedId,
    required this.face,
    required this.faceWeights,
    required this.nextId,
    required this.sips,
    required this.ratings,
    required this.history,
    this.turnId,
    GameProgress? progress,
    List<PlayerResult>? results,
    List<GameAward> awards = const [],
  }) : super(phase, progress: progress, results: results, awards: awards);

  factory ChanceView.fromJson(Map<String, Object?> json) {
    final card = json['card'];
    final faces = _list(json['face_weights']);
    return ChanceView(
      faceWeights: faces.length == 6 && faces.every((w) => w is int)
          ? faces.cast<int>()
          : null,
      phase: _str(json['phase']) ?? '',
      mode: _str(json['mode']) ?? '',
      cardText: card is Map ? _str(card['text']) : null,
      weights: [
        for (final w in _list(json['weights']))
          if (w is Map && w['player_id'] is String)
            ChanceWeight(
              playerId: w['player_id']! as String,
              weight: _int(w['weight']),
            ),
      ],
      pickedId: _str(json['picked_id']),
      nextId: _str(json['next_id']),
      turnId: _str(json['turn_id']),
      face: json['face'] is num ? (json['face']! as num).toInt() : null,
      sips: json['sips'] is num ? (json['sips']! as num).toInt() : null,
      ratings: VoteInfo.fromJson(json['ratings']),
      history: [
        for (final h in _list(json['history']))
          if (h is Map)
            ChanceHistory(
              playerId: _str(h['player_id']),
              text: _str(h['text']),
              face: h['face'] is num ? (h['face']! as num).toInt() : null,
            ),
      ],
      progress: GameProgress.fromJson(json['progress']),
      results: _results(json['results']),
      awards: _awards(json['awards']),
    );
  }

  static const ready = 'ready';
  static const shown = 'shown';

  static const chore = 'chore';
  static const qahvechi = 'qahvechi';
  static const dice = 'dice';
  static const wheel = 'wheel';

  final String mode;
  final String? cardText;
  final List<ChanceWeight> weights;
  final String? pickedId;
  final int? face;

  /// The weights of the six dice faces; null in the other modes.
  final List<int>? faceWeights;

  /// Whose dice come next; null in the other modes.
  final String? nextId;

  /// The player whose turn it is to roll or to go on; null from an older
  /// server (then every phone may).
  final String? turnId;

  /// 1 to 4 for the dice faces of the same number, else null.
  final int? sips;
  final VoteInfo ratings;
  final List<ChanceHistory> history;
}

/// `Room`, for the calling phone.
class Room {
  const Room({
    required this.id,
    required this.groupId,
    required this.game,
    required this.level,
    required this.status,
    required this.rev,
    required this.now,
    required this.deadline,
    required this.hostId,
    required this.isHost,
    required this.myPlayerIds,
    required this.players,
    required this.options,
    required this.view,
  });

  factory Room.fromJson(Map<String, Object?> json) {
    final game = _str(json['game']) ?? '';
    return Room(
      id: json['id']! as String,
      groupId: _str(json['group_id']) ?? '',
      game: game,
      level: _str(json['level']) ?? '',
      status: _str(json['status']) ?? RoomStatus.lobby,
      rev: _int(json['rev']),
      now: _int(json['now']),
      deadline: json['deadline'] is num
          ? (json['deadline']! as num).toInt()
          : null,
      hostId: _str(json['host_id']) ?? '',
      isHost: _bool(json['is_host']),
      myPlayerIds: _strings(json['my_player_ids']),
      players: [
        for (final p in _list(json['players']))
          if (p is Map) RoomPlayer.fromJson(Map<String, Object?>.from(p)),
      ],
      options: _map(json['options']),
      view: GameView.parse(game, json['view']),
    );
  }

  final String id;
  final String groupId;
  final String game;
  final String level;

  /// `lobby`, `playing` or `finished`; an unknown value is kept.
  final String status;
  final int rev;

  /// Server time in milliseconds when the answer was made.
  final int now;

  /// Milliseconds since the epoch, UTC; null when nothing is timed.
  final int? deadline;
  final String hostId;
  final bool isHost;
  final List<String> myPlayerIds;
  final List<RoomPlayer> players;
  final Map<String, Object?> options;
  final GameView? view;

  bool get knownGame => GameIds.known.contains(game);

  RoomPlayer? player(String? id) {
    if (id == null) return null;
    for (final p in players) {
      if (p.id == id) return p;
    }
    return null;
  }

  bool controls(String? id) => id != null && myPlayerIds.contains(id);

  /// The players of this phone that still play.
  List<RoomPlayer> get mine => [
    for (final id in myPlayerIds)
      if (player(id) case final p? when !p.left) p,
  ];

  /// An integer option, or [fallback].
  int intOption(String key, int fallback) => _int(options[key], fallback);
}
