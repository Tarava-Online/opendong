import '../../core/formatting.dart';
import '../../games/game_models.dart';
import '../../games/games_api.dart';
import '../../l10n/gen/app_localizations.dart';

/// Names and short texts of the games module. Unknown values fall back to a
/// neutral text instead of failing.

String gameName(AppLocalizations l10n, String game) => switch (game) {
  GameIds.pantomime => l10n.gamesNamePantomime,
  GameIds.truthDare => l10n.gamesNameTruthDare,
  GameIds.esmFamil => l10n.gamesNameEsmFamil,
  GameIds.chance => l10n.gamesNameChance,
  _ => l10n.gamesNameUnknown,
};

String gameBlurb(AppLocalizations l10n, String game) => switch (game) {
  GameIds.pantomime => l10n.gamesBlurbPantomime,
  GameIds.truthDare => l10n.gamesBlurbTruthDare,
  GameIds.esmFamil => l10n.gamesBlurbEsmFamil,
  GameIds.chance => l10n.gamesBlurbChance,
  _ => l10n.gamesUpdateApp,
};

String levelName(AppLocalizations l10n, String level) => switch (level) {
  'family' => l10n.gamesLevelFamily,
  'friends' => l10n.gamesLevelFriends,
  'ruthless' => l10n.gamesLevelRuthless,
  'adult' => l10n.gamesLevelAdult,
  _ => level,
};

/// The label of a stat or breakdown key of a result; null for a key this
/// build does not know, so that the screen shows nothing for it.
String? statLabel(AppLocalizations l10n, String key) => switch (key) {
  'truths' => l10n.gamesStatTruths,
  'dares' => l10n.gamesStatDares,
  'passes' => l10n.gamesStatPasses,
  'not_done' => l10n.gamesStatNotDone,
  'timed_out' => l10n.gamesStatTimedOut,
  'votes_against' => l10n.gamesStatVotesAgainst,
  'guessed' => l10n.gamesStatGuessed,
  'failed' => l10n.gamesStatFailed,
  'swapped' => l10n.gamesStatSwapped,
  'easy' => l10n.gamesStatEasy,
  'medium' => l10n.gamesStatMedium,
  'hard' => l10n.gamesStatHard,
  'unique' || 'unique_answers' => l10n.gamesStatUnique,
  'shared' || 'shared_answers' => l10n.gamesStatShared,
  'rejected' || 'rejected_answers' => l10n.gamesStatRejected,
  'rounds_won' => l10n.gamesStatRoundsWon,
  'rolls' => l10n.gamesStatRolls,
  'sips' => l10n.gamesStatSips,
  _ => null,
};

/// The chip text of an award, or null for a key this build does not know.
String? awardLabel(AppLocalizations l10n, String key, String name) =>
    switch (key) {
      'bravest' => l10n.gamesAwardBravest(name),
      'most_honest' => l10n.gamesAwardMostHonest(name),
      'most_passes' => l10n.gamesAwardMostPasses(name),
      'best_actor' => l10n.gamesAwardBestActor(name),
      'most_unique' => l10n.gamesAwardMostUnique(name),
      _ => null,
    };

String bandName(AppLocalizations l10n, String band) => switch (band) {
  Bands.adult => l10n.gamesBandAdult,
  Bands.teen => l10n.gamesBandTeen,
  Bands.child => l10n.gamesBandChild,
  Bands.small => l10n.gamesBandSmall,
  _ => band,
};

String bandHint(AppLocalizations l10n, String band) => switch (band) {
  Bands.adult => l10n.gamesBandAdultHint,
  Bands.teen => l10n.gamesBandTeenHint,
  Bands.child => l10n.gamesBandChildHint,
  Bands.small => l10n.gamesBandSmallHint,
  _ => '',
};

String columnName(AppLocalizations l10n, String column) => switch (column) {
  'name' => l10n.gamesColName,
  'family' => l10n.gamesColFamily,
  'city' => l10n.gamesColCity,
  'country' => l10n.gamesColCountry,
  'food' => l10n.gamesColFood,
  'animal' => l10n.gamesColAnimal,
  'fruit' => l10n.gamesColFruit,
  'color' => l10n.gamesColColor,
  'thing' => l10n.gamesColThing,
  'flower' => l10n.gamesColFlower,
  'job' => l10n.gamesColJob,
  'car' => l10n.gamesColCar,
  _ => column,
};

String statusName(AppLocalizations l10n, String status) => switch (status) {
  RoomStatus.lobby => l10n.gamesRoomLobby,
  RoomStatus.playing => l10n.gamesRoomPlaying,
  RoomStatus.finished => l10n.gamesRoomFinished,
  _ => '',
};

/// The text of a failed call.
String gamesErrorText(AppLocalizations l10n, GamesException e) =>
    switch (e.code) {
      GamesErrors.gamesLocked => l10n.gamesErrorLocked,
      GamesErrors.levelNotAllowed => l10n.gamesErrorLevel,
      GamesErrors.notAllowed => l10n.gamesErrorNotAllowed,
      GamesErrors.notFound => l10n.errorNotFound,
      GamesErrors.wrongPhase => l10n.gamesErrorWrongPhase,
      GamesErrors.notEnoughPlayers => l10n.gamesErrorNotEnough,
      GamesErrors.roomFull => l10n.gamesErrorRoomFull,
      GamesErrors.tooManyRooms => l10n.gamesErrorTooMany,
      GamesErrors.invalidAction => l10n.gamesErrorInvalid,
      GamesErrors.holdUsed => l10n.gamesErrorHoldUsed,
      GamesErrors.rateLimited => l10n.errorRateLimitedNoWait,
      GamesErrors.network => l10n.errorNetwork,
      _ => l10n.errorUnavailable,
    };

/// Persian digits for a number that the screen builds itself (a countdown).
String digits(int value) => toPersianDigits('$value');

/// `m:ss` from [ms] milliseconds, rounded up to whole seconds.
String clockText(int ms) {
  final total = (ms + 999) ~/ 1000;
  final minutes = total ~/ 60;
  final seconds = total % 60;
  return minutes == 0
      ? digits(seconds)
      : '${digits(minutes)}:${digits(seconds).padLeft(2, '۰')}';
}
