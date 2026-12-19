# Games contract

Design: [ADR-0016](../docs/adr/0016-games.md). This file fixes the rules, the engine interface and the
JSON of each game. `openapi.yaml` describes the same HTTP operations.

## 1. Words

- **player**: a person of the group in a room, a member or a dependent. `player_id` is the person id.
- **phone**: one signed-in member. It controls its own player and the dependents whose guardian it is.
- **guest**: a player without an account, such as the guest of an event. They are a name in one room,
  never a person of the group, and are gone with the room. The phone that added them plays for them and
  sets their band, as for a dependent.
- **host**: the member who opened the room. When the host leaves, the player who joined first takes over.
- **band**: `adult`, `teen`, `child` or `small`.
- All times are integer milliseconds since the epoch, UTC.

| Band | Default for a dependent with weight (permille) | Difficulties, in order of preference | Time |
| --- | --- | --- | --- |
| adult | 1000, and every member | 3, 2, 4, 1 | x 1.0 |
| teen | 700 to 999 | 2, 3, 1 | x 1.2 |
| child | 400 to 699 | 1, 2 | x 1.5 |
| small | 1 to 399 | 1 | x 2.0 |

A **nokhodi** player plays with no loss: no negative points, no penalty, time x 1.5 (the larger of the
two factors counts). Nokhodi players are never picked by the `chance` modes `chore` and `dice`. Mode
`chore` picks adults and teens, `qahvechi` picks adults only, `dice` and `wheel` pick every band.

## 2. HTTP

Base path `/groups/{group_id}/games`. Bearer token as everywhere. Who is not an active member of the
group gets 404 `not_found`. Every answer that has a room is a `Room` for the calling phone.

| Operation | Body | Answer |
| --- | --- | --- |
| `GET /` | | `{can_open, fal_iraj, adult_confirmed, games: [{game, levels, locked_levels, level_rules, min_players, max_players}]}` |
| `GET /rooms?after_token=T&wait=S` | | `{rooms: [RoomSummary], token}`, open rooms, newest first; 204 when `token` is still T after S seconds (0 to 20; T at most 64 characters) |
| `POST /rooms` | `{game, level, options, name?, invite_person_ids?}` | 201 `Room`; the caller has joined |
| `GET /rooms/{room_id}?after_rev=N&wait=S` | | 200 `Room`, or 204 when `rev` is still N after S seconds (0 to 20) |
| `POST /rooms/{room_id}/join` | `{player_ids?}` | `Room`; default the caller alone |
| `POST /rooms/{room_id}/guests` | `{name, band?}` | `Room`; the phone must have its own player in it |
| `POST /rooms/{room_id}/leave` | `{player_ids?}` | 204; default all players of the phone |
| `PATCH /rooms/{room_id}/players/{player_id}` | `{band?, nokhodi?, team?, driver?}` | `Room` |
| `POST /rooms/{room_id}/start` | `{}` | `Room`; host only; a room that already plays is returned as it is |
| `POST /rooms/{room_id}/actions` | `{action_id, player_id, type, data}` | `Room` |
| `POST /rooms/{room_id}/again` | `{}` | `Room` back in `lobby` with the same players; host only |
| `DELETE /rooms/{room_id}` | | 204; host only |

- **Levels**, from the mildest: `family` < `friends` < `ruthless` < `adult`. A room plays the items of
  its level and of every level before it; an adult room plays only `ruthless` and `adult` items
  when the game has an adult pack. `friends`, `ruthless` and `adult` are for adults: a child or
  teen whose turn it is gets the items of `family` only (see section 3). In the catalog, `levels` are the
  levels a room can be opened at on this server and `locked_levels` are the ones the game supports but
  that are not available (today only `adult`, while the server has no adult pack for the game).
  `level_rules` maps a level to the rules (strings) that the app shows before a room of that level
  starts; it is `{}` when the game has none. The app must not offer a locked level.
- The level `adult` comes from packs outside the repository (setting `OPENDONG_GAMES_ADULT_PACK_DIR`,
  section 3). Without a loaded adult pack for the game, opening a room at `adult` is 403
  `level_not_allowed`; with one it works like `ruthless`.
- **18+ confirmation.** Every 18+ feature needs the person's own confirmation on the server
  (`POST /v1/me/adult-confirmation`, withdrawn with `DELETE`; `adult_confirmed` of `GET /v1/me`). One
  rule: a member may get 18+ content only when their own user has confirmed, and another member's
  confirmation never counts for them. In a room of the level `adult`: opening needs the caller confirmed
  and joining needs the joiner confirmed (403 `adult_confirmation_required`); a dependent or a guest can
  never be a player of it (403 `level_not_allowed`, also for a guest added later); `start` checks every
  player again, because a confirmation can be withdrawn (403 `adult_confirmation_required`). Withdrawing
  deletes no room: the room stays, and cannot be started while a player has not confirmed. Any member can
  read a room of the group, but once an `adult` room has started its `view` is null for a caller who has not
  confirmed: one who only watches, and a player who has withdrawn.
- `action_id` is a UUID made by the phone. A repeated one changes nothing and answers the current room.
- Joining is possible in `lobby`, and in `playing` for `truth_dare` and `chance` only.
- `PATCH` is for the host, and for the phone that controls the player. Only a dependent can get another
  band than `adult`, and only the phone of the guardian sets it: the host gets 403 `not_allowed`.
  `team` changes only in `lobby`. `band`, `nokhodi` and `driver` change in `lobby`, and in a running room of a
  `late_join` game (`chance`, `truth_dare`) only for a player of the caller's own phone (itself, its dependents,
  its guests): the host cannot change the settings of other people's players, and a game that is started by
  hand (`pantomime`, `esm_famil`) takes no change after the start.
- A player who leaves during a game is skipped. Below `min_players` the game finishes.
- One group has at most 5 open rooms. A phone is in at most one room of a group; joining another one
  leaves the first.
- `again` makes a finished room open again, so it needs what opening needs: the chat right
  (403 `games_locked`) and fewer than 5 open rooms in the group (409 `too_many_rooms`). Players whose phone
  is in another open room by then are not carried over; the phone of the host leaves its other rooms.
- When the server cannot wake a long poll (no realtime service, or too many waiting requests), it reads
  the room again every 2 seconds until `wait` is over.
- Rate limits per user: 10 rooms an hour; 120 actions a minute; `join`, `leave`, `PATCH`, `start`, `again`
  and `DELETE` together 120 a minute; `GET /rooms` and `GET /rooms/{room_id}` together 300 a minute.

### Errors

Error body as everywhere. Codes of this module:

| Status | Code | When |
| --- | --- | --- |
| 403 | `games_locked` | the caller has no chat right and opens a room |
| 403 | `level_not_allowed` | level `adult` and the game has no adult pack loaded (or no `adult` level); a dependent or a guest joins or is added to a room of the level `adult` |
| 403 | `adult_confirmation_required` | 18+ content (a room of the level `adult`, the fal) and the caller has not confirmed they are 18+; or `start` of an `adult` room while a player has not (any more) |
| 403 | `not_allowed` | not the host, or the phone does not control the player |
| 404 | `not_found` | no such group, room or player for the caller |
| 404 | `fal_unavailable` | the fal is asked for and no fal pack is loaded |
| 409 | `wrong_phase` | the action or the operation does not fit now |
| 409 | `hold_used` | `hold` of a dare that was already put on hold in this turn |
| 409 | `not_enough_players`, `room_full`, `too_many_rooms` | |
| 422 | `invalid_action` | unknown type or bad data |
| 429 | `rate_limited` | |

### Room

```json
{
  "id": "uuid", "group_id": "uuid", "game": "pantomime", "level": "family",
  "status": "lobby", "rev": 7, "now": 1765800000000, "deadline": null,
  "host_id": "person uuid", "is_host": true, "my_player_ids": ["person uuid"],
  "players": [{"id": "person uuid", "name": "text", "dependent": false, "band": "adult",
    "nokhodi": false, "guest": false, "driver": false, "team": 0, "score": 0, "left": false}],
  "options": {}, "name": null, "invited_person_ids": [], "view": null
}
```

`status` is `lobby`, `playing` or `finished`. `team` is 0, 1 or null. `view` is null in `lobby`, and in a
started `adult` room for a caller who has not confirmed they are 18+.
`now` lets the phone correct its clock. `RoomSummary` is `{id, game, level, status, host_id, host_name, name,
options, player_count, joined, invited}`. Unknown fields and unknown `view.phase` values must not crash the app.

Amendment of 2026-12-19:

- `name` (text or null) and `invited_person_ids` are set when the room is opened and shown to the members of the
  group (every caller is one). `name` is trimmed, at most 40 characters, with the rules of a guest name; an empty
  name is null; anything else is 422 `invalid_action`. `invite_person_ids` are active members of the group, at
  most 30, duplicates dropped; a guest, a dependent, an unknown id or one of another group is 422
  `invalid_action`. `options` is what the engine validated and nothing else.
- `RoomSummary.options` is the `options` of the room (for `chance` it has `mode`), `host_name` the display name
  of the host as of now, and `invited` is true when the caller is in the invited ids and has no active player in
  the room.
- `token` of the list is opaque: a hash of the room summaries exactly as this caller sees them, sorted by room
  id (not of `rev`; a roll, a rating or a band in a running room does not change it). With `after_token` equal to the current token the request waits up to `wait` seconds for a change and
  answers 204 when nothing changed. An open, a delete and a change of what a summary shows (status, number of active
  players, host, name, invitations, options) wake it (Redis channel `od:games:group:<group id>`; the payload is
  not used and the request reads again); a game action does not. Without a subscriber, or
  without a free place, the server reads the list again every 2 seconds. At most 1 waiting list request per user
  and group and 4 per user over all groups (the older one is answered 204); it is separate from the 2 waiting room requests per user and never
  displaces one.
- **Start by itself.** A game that can be joined while it runs (`late_join`: `truth_dare`, `chance`) goes from
  `lobby` to `playing` as soon as its active players reach `min_players`, in the same transaction as the
  `POST /rooms`, `join` or `guests` that added the last one, with the checks of `start` (so an `adult` room does not
  start while a player has no 18+ confirmation, or is no longer in the group: the room simply stays a `lobby`,
  also after `again`, and a confirmed member who joins is never refused because of somebody else; only `start` by
  the host answers `adult_confirmation_required`). `chance` plays at once after opening,
  `truth_dare` when the second player joins. `pantomime` and `esm_famil` start only with `start`. `again` still
  returns the room to `lobby`.
- In a game that runs and has `late_join`, `PATCH` of `band`, `nokhodi` and `driver` is allowed for the player of
  the caller's own phone (never the host for others, never `team`); the engine's row is updated and a band below
  `adult` must still have a pack. Everything else about `PATCH` is as before.

## 3. Engine interface

`server/app/games/engine.py`. State is JSON only: dict, list, str, int, bool, None.

```python
@dataclass(frozen=True)
class Player:
    id: str
    band: str            # adult, teen, child, small
    nokhodi: bool
    team: int | None
    driver: bool = False

@dataclass(frozen=True)
class Ctx:
    now: int             # milliseconds
    rng: random.Random
    items: Sequence[PackItem]   # the pack of the game, already cut to the level of the room

class GameError(Exception):
    code: str            # wrong_phase, not_allowed, invalid_action, not_enough_players, hold_used

class Engine(Protocol):
    game: str
    levels: tuple[str, ...]
    min_players: int
    max_players: int
    teams: bool
    late_join: bool
    def options(self, raw: dict) -> dict: ...            # validated, with defaults
    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict: ...
    def apply(self, state: dict, player_id: str, type: str, data: dict, ctx: Ctx) -> dict: ...
    def tick(self, state: dict, ctx: Ctx) -> dict: ...   # passes every deadline that is over
    def leave(self, state: dict, player_id: str, ctx: Ctx) -> dict: ...
    def join(self, state: dict, player: Player, ctx: Ctx) -> dict: ...  # only with late_join
    def view(self, state: dict, mine: frozenset[str], ctx: Ctx) -> dict: ...
    def deadline(self, state: dict) -> int | None: ...
    def scores(self, state: dict) -> dict[str, int]: ...
    def finished(self, state: dict) -> bool: ...
```

No function changes its input. `tick` is called before every `apply` and `view`; it returns an equal
state when nothing is over. Actions are not allowed to depend on anything outside the arguments.
`view` must never hold a secret of a player outside `mine`, also not indirectly (ids, lengths, order).

`PackItem` is `{id, text, level, difficulty, category, kind}`. `kind` is a string or null. `level` is one of
`family`, `friends`, `ruthless`, `adult`. Pack files of the repository may hold `family`, `friends` and
`ruthless` items; an `adult` item in one is a `PackError` and stops the server at startup. Adult items come
from the directory `OPENDONG_GAMES_ADULT_PACK_DIR` (empty or unset: none): if `<dir>/<game>.json` exists,
it has the same format and every item has the level `adult`, ids must not collide with the ids of the
repository pack, and its items are added to that game's pack (a bad file is a `PackError` at startup). The
level of a room cuts the pack as in section 2. Engines declare their `levels`: `truth_dare` has all four,
the others `family` and `friends`. `Ctx.level` is the level of the room. A player below
the band `adult` only gets items of the level `family`. Items do not repeat in a room until the pool is
empty. When no item of a preferred difficulty is left, the next one in the list counts; after that any
item that the level rule allows. The level rule looks at the player whose turn it is: a child in the
room does not lower the level of the turns of the others.

Registry: `server/app/games/registry.py` has `ENGINES: dict[str, Engine]`. Packs:
`server/app/games/packs/<game>.json` as `{"pack": "<game>", "version": 1, "items": [...]}`.

## 4. Games

`mine` in `vote` and `ratings` is an object `{player_id: bool}` with the votes that the players of this
phone have already cast. The actions `next` (truth_dare), `confirm` and `finish` belong to the host: the
service checks that, the engine does not know the host.

`secret` in a view is `{"player_id", "text", "category"}` and is only sent to the phone that controls that
player. The phone covers it until the player taps.

**Every view** of every game also has these three fields:

- `progress`: `{round, rounds, turns_done, turns_left, deadline}`, for the status header. `rounds` and
  `turns_left` are null where the game has no fixed end (`chance`). `deadline` is the time (ms) the phone
  counts down to now, or null. `turns_left` counts the turn in progress, and is 0 when the game is
  finished.
- `results`: null until the game is finished, then one entry per player of the game (also who left), best
  score first: `{player_id, score, rank, stats: {counter: int}, parts: [{key, count, points}]}`. Equal
  scores share a rank (1, 1, 3). `parts` split the score by source; keys are stable English words that
  the app translates. Counters that do not add points have `points` 0.
- `awards`: null until the game is finished, then `[{key, player_id, value}]`. An award is only given
  when the value is above 0 and one player has it alone (a tie gives none).

### 4.1 pantomime (2 teams, 4 to 20 players, family and friends)

Options: `rounds` 1 to 5 (default 2), `seconds` 30 to 180 (default 60), `balance` `random` or `keep`
(default `keep`). `keep` uses the teams of the lobby; players without a team are spread. While the room is
`playing` or `finished`, `team` of a player in `Room` is the team they play in. A team needs 2
players. One round is one turn per team; actors of a team take turns.

View: `{phase, round, rounds, team, actor_id, choices, category, points, secret, team_scores: [0, 0], words_done, word, objection,
objections_left: [1, 1], vote: {yes, no, voters, mine}, last, progress, results, awards}`. `word` is null until the turn result
shows it. `choices` is for the phone of the actor in `ready`, null for everybody else: `[{category, levels:
["easy", "medium", "hard"]}]`. `category` and `points` are public from `begin` to the end of the turn.

| Phase | Deadline | Actions |
| --- | --- | --- |
| `ready` | none | actor `begin` `{"category": "...", "level": "hard"}`, or `{}` for a random word |
| `acting` | seconds x time factor | actor `skip` (once a turn, new word); a player of the OTHER team `correct`, `foul` |
| `result` | 10 s | a player of the team that lost the point: `object`, once a round per team |
| `vote` | 15 s | everyone but the actor `vote` `{"agree": true}` |
| `finished` | | |

One turn is one word. The actor picks a category and a level; `easy` is worth 10 points, `medium` 20, `hard` 30.
A level is an easier word for a child than for an adult (and `small` has no `hard`). A team cannot pick the same
category and level twice in a row. A random word has the points of the level it falls in: its difficulty is
drawn, adults 2, 3 or 4, teens 2 or 3, children the easy ones. `skip` keeps the pick.
`correct` gives the acting team the points, `foul` or the deadline gives 0. `last` is
`{team, actor_id, word, points, outcome}` with `outcome` `correct`, `foul`, `timeout` or `cancelled`. `object` asks to turn
`correct` into `foul` or `foul` into `correct`. A majority of `agree` turns it. A tie cancels the word: 0
points. A lost objection costs the objecting team 10 points, but not if a nokhodi player objected. A score
does not go below 0. The player score is the score of the team.

`progress`: `round` as above, `turns_done` the turns that ended, `turns_left` `2 x rounds - turns_done`,
`deadline` that of the phase. Stats per player, as the actor: `guessed`, `failed` (a `foul` or the deadline),
`swapped` (`skip`), and `easy`, `medium`, `hard` (words guessed, by level). They follow the final outcome of
a turn: an objection that turns `correct` into `foul` moves the count. `parts` are `easy`, `medium`, `hard`
with count and 10, 20, 30 points each. Award: `best_actor` (most `guessed`).

### 4.2 truth_dare (cards, 2 to 20 players, levels family, friends, ruthless, adult)

Options (all optional; `options` is stored as validated, with every key):

| Option | Values | Default | Meaning |
| --- | --- | --- | --- |
| `rounds` | 1 to 10 | 3 | one round is one turn of every player who plays at the start; turns = `rounds x players` |
| `cards` | 5 to 60 | | old clients: a total number of turns; counts only when `rounds` is not sent; stored as `null` otherwise |
| `turn_seconds` | 0, 30, 60, 90 | 0 | time of the phases `choose` and `card`; 0 is no timer |
| `passes` | 0 to 5 | 2 | free passes per player |
| `truth_points` | 1 to 5 | 1 | points of a done truth |
| `dare_points` | 1 to 5 | 2 | points of a done dare |

Anything else is 422 `invalid_action`. Pack `kind` is `truth` or `dare`.

Levels: `ruthless` and `adult` use the rules of `friends` (adults only; a child or teen in the turn gets
`family` cards, and a card of any level above `family` names only adults). The pack has no `friends`
card above difficulty 3: the difficulty 4 cards are `ruthless`. `level_rules` of this game has
`ruthless`: three strings that the app shows before the room starts. A skip (`pass`) is free at
`ruthless` and `adult`: no pass is used and no point is lost (the `passes` counter still counts it).

View: `{phase, player_id, card: {id, kind, text, other_id} | null, cards_left, passes_left, passes_by_player:
{player_id: n}, free_skip, vote: {yes, no, voters, mine}, hold: {until, used, can_hold}, progress, results,
awards}`. The card is public. When
`text` holds `{b}`, the app puts the name of the player `other_id` there (null otherwise). Adults get cards
of difficulty 3 first and of 4 in the second half of the game (where the level has them), teens 3.
`player_id` is the current player and `passes_left` is that of the current player (`passes` at the start).
`cards_left` is the number of turns that did not start yet (the turn of a card in `card` or `vote` is
already taken off). `free_skip` is true at `ruthless` only; at `adult` a skip costs like below ruthless. An adult room deals only ruthless and adult cards.

| Phase | Deadline | Actions |
| --- | --- | --- |
| `choose` | `turn_seconds` (if not 0) | current `choose` `{"kind": "truth"}` |
| `card` | `turn_seconds` (if not 0), from the choice; 5 minutes during a hold | current `done`; current `pass`; current or host `hold`, `resume` (dare only) |
| `vote` | 20 s | everyone else `vote` `{"agree": true}` |
| `finished` | | |

`done` starts the vote; half or more `agree`, or no vote at all, gives the points of the kind of the card
(`truth_points` or `dare_points`). `pass` costs one pass; with none left it costs 1 point (not below 0, never
for nokhodi). It ends the turn. When the time of `choose` or `card` is over, the player loses the turn:
no points, no pass is used, `timed_out` counts, and the next player starts with a full time. A turn lost in
`choose` is also counted as a turn of the game. With 2 players the other one votes alone. The host may
send `next` in any phase when the current player is gone or sleeps (no turn is counted).

Hold time: on a `dare` card in `card` the current player or the host may send `hold` (no data) once per
turn. A second `hold` in the turn is 409 `hold_used`; `hold` in another phase or on a `truth` card is 409
`wrong_phase`; any other player gets 403 `not_allowed` (the route checks it, as for `next`). `hold` keeps
the time left of the turn (`null` in a room without a timer) and the deadline becomes 5 minutes from now:
`hold: {until, used, can_hold}` of the view has `until` (the end of the hold, `null` when no hold runs),
`used` (a hold was used in this turn) and `can_hold` (phase `card`, a dare, not used yet). `progress.deadline`
is always the effective one (the hold, or the turn). When `until` passes, the hold ends by itself and the
turn timer goes on with the time that was left (no deadline in a room without a timer); the turn is not
lost. `resume` (current player or host, only while a hold runs, else 409 `wrong_phase`) ends the hold early
the same way. `done` during a hold goes to the vote as usual (20 s) and ends the hold. Every new turn starts
with `{until: null, used: false}`. A room saved before holds existed has no hold in its state: it counts as
not used.

`progress`: `rounds` is `ceil(turns / players at the start)`, `round` the round of the current turn.
`results`: stats `truths`, `dares` (done and accepted), `passes`, `not_done` (vote failed), `timed_out`,
`votes_against` (all the "no" votes the player received). `parts`: `truths` (count, count x `truth_points`),
`dares` (count, count x `dare_points`), `passes` and `not_done` (0 points). Awards: `bravest` (most
dares), `most_honest` (most truths), `most_passes`.

### 4.3 esm_famil (forms, 2 to 20 players, family)

Options: `rounds` 1 to 10 (default 3), `seconds` 60 to 300 (default 120), `columns` 3 to 10 of
`name, family, city, country, food, animal, fruit, color, thing, flower, job, car` (default `name, family,
city, food, animal, fruit, color, thing`). Pack items are the letters; `difficulty` 1 is an easy letter. One letter
per round for all. When a `child` or `small` player plays, only difficulty 1 and 2.

View: `{phase, round, rounds, letter, columns, submitted: [player_id], my_answers: {player_id: {column:
text}}, sheet: [{player_id, answers: {column: {text, points, rejected, votes_against}}}] | null, progress,
results, awards}`. `sheet` is null in `write`.

`progress`: `turns_done` is the number of rounds confirmed, `turns_left` `rounds - turns_done`, `deadline` that of
`write`. Stats per player (summed over the confirmed rounds): `unique` (answers with 10 or 20 points) and
`unique_points`, `shared` (answers with 5 points) and `shared_points`, `rejected` (answers dropped by the others'
vote), `rounds_won` (the best score of a round, above 0; a tie counts for each). `parts`: `unique`, `shared`,
`rejected` (0 points). Award: `most_unique`.

| Phase | Deadline | Actions |
| --- | --- | --- |
| `write` | seconds | `save` `{"answers": {}}` (draft), `submit` `{"answers": {}}` |
| `check` | none | `reject` `{"player_id", "column", "on": true}`, host `confirm` |
| `finished` | | |

The first `submit` of a player who is not `child` or `small` cuts the deadline to at most 20 s from then; `child`
and `small` players may still save until 40 s from then. All submitted ends `write` at once. A text has at most 40
characters and is trimmed. Letters are compared after folding Arabic forms to Persian ones, removing
diacritics and the half space, and `آ` counts as `ا`. An empty or wrong first letter gives 0. An answer rejected
by more than half of the other players gives 0. A unique answer gives 20 if nobody else has a valid one in the column, otherwise 10; the
same answer as someone else gives 5. `confirm` adds the points and starts the next round.

### 4.4 chance (1 to 30 players, family and friends)

Options: `mode`: `chore`, `qahvechi`, `dice` or `wheel`. The weights are always shown.

View: `{phase, mode, card: {id, text} | null, weights: [{player_id, weight}], picked_id, face, face_weights, next_id, turn_id, sips, ratings: {yes, no,
mine}, history: [{player_id, text, face}], progress, results, awards}`. `history` has the last 10.
`progress` has no fixed end: `rounds` and `turns_left` are null, `turns_done` is the number of picks that
were shown and passed on (`next`), `round` is `turns_done + 1`, `deadline` null. Stats per player: `rolls`
(the player sent `roll`), `picks_<mode>` (times picked in the mode of the room: `picks_chore`,
`picks_qahvechi`, `picks_dice`, `picks_wheel`), and by mode `swaps` (chore), `agrees` (qahvechi, the points),
`sips` (dice). `parts`: the picks (0 points), `agrees` with its points in `qahvechi`, `sips` in `dice`. `awards`
is `[]` when finished.

| Phase | Actions |
| --- | --- |
| `ready` | `roll` of an adult who has the turn, or of the host's phone |
| `shown` | `rate` `{"agree": true}` (not the picked one), `next` of an adult who has the turn, or of the host's phone |

**Turn (every mode).** One cursor rotates through the players that the mode can pick (`dice_at` in the state):
`turn_id` is the player whose turn it is, in `ready` the one who rolls next, in `shown` the one who rolled (null
when that player has left: then any adult may send `next`; null in `finished`). `roll` and `next` of anybody else are
`not_allowed`, unless the phone of the host sends them (for the owner of the turn; the cursor moves to the owner).
A player below `adult` still cannot send `roll` or `next`, so the host's phone plays such a turn. `dice` keeps
`next_id`, the player who rolls after the one shown. Mode ids stay `chore`, `qahvechi`, `dice` and `wheel`; the
app shows `dice` as «قهوه‌چی» and `qahvechi` as «مهمان‌دار».

- `chore`: a chore card and a person. `weight` = 100 at the start; the picked one drops to a third, everyone else
  grows by 20, at most 300. The picked player may `swap` once per room: a new pick without them. The card stays,
  unless the new pick is below `adult` and the card is not of the level `family`: then a new card is drawn.
- `qahvechi`: picks who serves this round among the adults, same weights. The others rate with `rate`; one point per
  `agree`. The last one picked is never picked again at once, unless they are the only one who can be picked.
- `dice`: the picked player is the next one in order, of any band, never a nokhodi player.
  Faces 1 to 6 have the weights 28, 23, 17, 10, 13, 9. The weight of 5 grows by 25 for a `driver` and by 4
  for every sip that the player had above the average of those who roll, to 50 at most. Counted sips: the
  number of the faces 1 to 4, and one for everyone on a 6. Faces 1 to 4 show
  `sips` with that number; 5 means "you choose someone" and 6 means "everyone", both with `sips` null. `face_weights` is the
  list of the six weights of the player `next_id` (in `shown`: of the one who rolled); both are missing in
  the other modes. For a driver and for a player below `adult` the app says that the sips are juice or soda, and it says so on
  the faces 5 and 6 too when such a player is in the room. For adults the app never names a drink.
- `wheel`: one fair pick among all players.

There is no deadline. It ends when the host sends `finish`.

## 5. Iraj Mirza fal (18+)

A poem drawn at random, for adults only. The poems are not in the repository: the pack is the file
`<OPENDONG_GAMES_ADULT_PACK_DIR>/fal_iraj.json`, read and validated at startup like the other packs (a bad
file stops the start; no directory or no file means the fal is not available):

```json
{"pack": "fal_iraj", "version": 1, "source": "text", "poems": [
  {"id": "text", "title": "text", "form": "text", "source_url": "/path/on/the/source",
   "lines": ["hemistich", "..."], "positions": [0, 1], "summary": "text or null"}]}
```

Ids are unique; `lines` are non-empty texts (1 to 200 of them, 400 characters at most) and `positions` has one
entry per line: the Ganjoor verse position, `0` first hemistich (right), `1` second (left), `2` and `3`
centred band lines, `-1` paragraph.

- **Catalog**: `GET /groups/{group_id}/games` has `fal_iraj`: `unavailable` (no pack loaded), `locked` (the
  caller has no games right, the right to open a room), `confirm` (allowed, except that the caller has not
  confirmed they are 18+) or `open`. The app shows the fal when it is `open`, and asks for the confirmation
  first when it is `confirm`. The catalog also has `adult_confirmed` (boolean).
- `GET /groups/{group_id}/games/fal/iraj` -> 200 `{poem: {id, title, form, source_url, lines, positions,
  summary}}`, a random poem. Errors: 404 `not_found` (not an active member), 403 `games_locked` (no games
  right, as opening a room), 403 `adult_confirmation_required` (the caller has not confirmed they are 18+), 404
  `fal_unavailable` (no pack loaded), 429 `rate_limited` (reads share the 300 a minute of the rooms).
