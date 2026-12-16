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
| `GET /` | | `{can_open, games: [{game, levels, min_players, max_players}]}` |
| `GET /rooms` | | `{rooms: [RoomSummary]}`, open rooms, newest first |
| `POST /rooms` | `{game, level, options}` | 201 `Room`; the caller has joined |
| `GET /rooms/{room_id}?after_rev=N&wait=S` | | 200 `Room`, or 204 when `rev` is still N after S seconds (0 to 20) |
| `POST /rooms/{room_id}/join` | `{player_ids?}` | `Room`; default the caller alone |
| `POST /rooms/{room_id}/guests` | `{name, band?}` | `Room`; the phone must have its own player in it |
| `POST /rooms/{room_id}/leave` | `{player_ids?}` | 204; default all players of the phone |
| `PATCH /rooms/{room_id}/players/{player_id}` | `{band?, nokhodi?, team?, driver?}` | `Room` |
| `POST /rooms/{room_id}/start` | `{}` | `Room`; host only |
| `POST /rooms/{room_id}/actions` | `{action_id, player_id, type, data}` | `Room` |
| `POST /rooms/{room_id}/again` | `{}` | `Room` back in `lobby` with the same players; host only |
| `DELETE /rooms/{room_id}` | | 204; host only |

- `action_id` is a UUID made by the phone. A repeated one changes nothing and answers the current room.
- Joining is possible in `lobby`, and in `playing` for `truth_dare` and `chance` only.
- `PATCH` is for the host, and for the phone that controls the player. Only a dependent can get another
  band than `adult`, and only the phone of the guardian sets it: the host gets 403 `not_allowed`.
  `band`, `nokhodi` and `driver` change only in `lobby`.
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
| 403 | `level_not_allowed` | level `adult` |
| 403 | `not_allowed` | not the host, or the phone does not control the player |
| 404 | `not_found` | no such group, room or player for the caller |
| 409 | `wrong_phase` | the action or the operation does not fit now |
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
  "options": {}, "view": null
}
```

`status` is `lobby`, `playing` or `finished`. `team` is 0, 1 or null. `view` is null in `lobby`.
`now` lets the phone correct its clock. `RoomSummary` is `{id, game, level, status, host_id, player_count,
joined}`. Unknown fields and unknown `view.phase` values must not crash the app.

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
    code: str            # wrong_phase, not_allowed, invalid_action, not_enough_players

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

`PackItem` is `{id, text, level, difficulty, category, kind}`. `kind` is a string or null. A player below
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

### 4.1 pantomime (2 teams, 4 to 20 players, family and friends)

Options: `rounds` 1 to 5 (default 2), `seconds` 30 to 180 (default 60), `balance` `random` or `keep`
(default `keep`). `keep` uses the teams of the lobby; players without a team are spread. While the room is
`playing` or `finished`, `team` of a player in `Room` is the team they play in. A team needs 2
players. One round is one turn per team; actors of a team take turns.

View: `{phase, round, rounds, team, actor_id, choices, category, points, secret, team_scores: [0, 0], words_done, word, objection,
objections_left: [1, 1], vote: {yes, no, voters, mine}, last}`. `word` is null until the turn result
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

### 4.2 truth_dare (cards, 2 to 20 players, family and friends)

Options: `cards` 5 to 60 (default 20). Pack `kind` is `truth` or `dare`.

View: `{phase, player_id, card: {id, kind, text, other_id} | null, cards_left, passes_left, vote: {yes, no, voters,
mine}}`. The card is public. When `text` holds `{b}`, the app
puts the name of the player `other_id` there (null otherwise). A card of the level `friends` names only adults.
Adults get cards of difficulty 3 first and of 4 in the second half of the game, teens 3. `passes_left` is that of the current player (2 at the start).

| Phase | Deadline | Actions |
| --- | --- | --- |
| `choose` | none | current `choose` `{"kind": "truth"}` |
| `card` | none | current `done`; current `pass` |
| `vote` | 20 s | everyone else `vote` `{"agree": true}` |
| `finished` | | |

`done` starts the vote; half or more `agree`, or no vote at all, gives 1 point. `pass` costs one pass; with
none left it costs 1 point (not below 0, never for nokhodi). It ends the turn. With 2 players the other one votes alone. The
host may send `next` in any phase when the current player is gone or sleeps.

### 4.3 esm_famil (forms, 2 to 20 players, family)

Options: `rounds` 1 to 10 (default 3), `seconds` 60 to 300 (default 120), `columns` 3 to 10 of
`name, family, city, country, food, animal, fruit, color, thing, flower, job, car` (default `name, family,
city, food, animal, fruit, color, thing`). Pack items are the letters; `difficulty` 1 is an easy letter. One letter
per round for all. When a `child` or `small` player plays, only difficulty 1 and 2.

View: `{phase, round, rounds, letter, columns, submitted: [player_id], my_answers: {player_id: {column:
text}}, sheet: [{player_id, answers: {column: {text, points, rejected, votes_against}}}] | null}`. `sheet` is null
in `write`.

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

View: `{phase, mode, card: {id, text} | null, weights: [{player_id, weight}], picked_id, face, face_weights, next_id, sips, ratings: {yes, no,
mine}, history: [{player_id, text, face}]}`. `history` has the last 10.

| Phase | Actions |
| --- | --- |
| `ready` | any adult `roll` |
| `shown` | `rate` `{"agree": true}` (not the picked one), any adult `next` |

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
