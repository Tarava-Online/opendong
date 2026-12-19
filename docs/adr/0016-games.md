# 0016. Party games in a group

- Status: Proposed
- Date: 2026-12-15

## Context

Groups want party games on their own phones: pantomime, truth or dare, esm-famil, a loaded dice and
pickers for chores. A phone must never receive a secret that belongs to another player. Children
play too and need easier words. An installed app cannot load new code, so new content must come as
data.

## Decision

1. **Pure engines.** Each game is a pure Python engine on the server. It gets the state, an action,
   the time and a random source, and returns the new state. It does no I/O. `view` returns what one
   phone may see.
2. **State in one row.** `game_rooms` holds the room with a version number `rev`. The tenant is the
   group, with forced row level security. Every change locks the row. Only the server process reads
   the raw state; every response is built by `view`.
3. **Long poll, not the chat socket.** A phone asks for the room with the `rev` it knows and waits up
   to 20 seconds. Redis carries only the room id and the `rev`. The chat gateway stays unchanged. No
   database session is held while a request waits.
4. **Deadlines without a worker.** A deadline is stored in the state and judged when the next request
   arrives. Each phone asks again when its own countdown ends.
5. **Who may open a room.** A member who has the chat right in this group, also through a gift. Every
   active member of the group may join. A guest has
   no account: a player adds them by name and plays for them on the same phone. The name is kept in
   the room only, so no door into the group opens and nothing depends on ADR-0012.
6. **Children.** A dependent gets a difficulty band from the share weight. Only the phone of
   the guardian changes it, not the host. Below the adult band a player only gets content of the
   family level, whatever the level of the room. The phone of the guardian plays for the
   dependent. In the dice game the sips of a player below the adult band are juice or soda, and
   the app says so.
7. **Levels.** `family` and `friends`. The level `adult` is refused in this version. If it comes, it
   will need its own decision, and it will never be open to dependents.
8. **No money.** Points never turn into money or into an expense.
9. **Short life.** A room is gone for every request 24 hours after its last change, and the
   periodic sweeper of the server deletes it, also in a group that stopped playing. No history is
   kept.

The wire format and the rules are in [`contract/games.md`](../../contract/games.md).

## Amendment, 2026-12-19

Owner decision for the epic "Simpler sign-up, clearer groups, better games" (server part):

- A room has an optional `name` and a list of invited members. They live in the existing `options`
  column under a reserved key that the store splits off on every read, so the engine still sees
  only its own options and no migration is needed. The room summary shows `options`, `name`,
  `invited` and the name of the host.
- `GET /rooms` is a long poll like the room: an opaque `token` (a hash of the room
  summaries as the caller sees them, not of `rev`), `after_token` and `wait`. A second Redis channel per group,
  `od:games:group:<group id>`, is published from the same place as the room channel, only when a summary can change (open, delete,
  status, active players, host, name, invitations, options), so a game action wakes no list. The list has
  its own limit in the hub (1 waiting request per user and group, 4 per user) so it never displaces a room
  poll.
- A game that can be joined while it runs starts by itself when its players reach the minimum
  (`chance` at once, `truth_dare` with the second player), in the transaction that added the player and
  with the checks of `start`. `start` of a room that already plays is not an error. When those checks fail
  the room stays a lobby. In a running game of this kind `band`, `nokhodi` and `driver` of a player can be
  changed by the phone of that player (never by the host for others, never `team`).
- `chance` has one rotating turn for all modes (`turn_id`); `roll` and `next` are for the owner of
  the turn or the phone of the host.

## Consequences

- A new word pack needs a server release only. A new kind of screen needs an app release.
- Long polling keeps one HTTP request open per phone in a room. The number of requests that wait
  for a wake-up is limited per user and per process; a request over that, or without a subscriber,
  reads its room every 2 seconds instead. Reads and writes are rate limited per user.
- A dishonest player can still look at a neighbour's phone. The other team judges, and one objection
  per round goes to a vote.
