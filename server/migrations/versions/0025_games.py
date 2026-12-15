"""Party games: the room table and the rule who may open a room.

Design: docs/adr/0016-games.md, contract/games.md. Run as ``opendong_owner``.

- ``game_rooms``: one row per room, with forced RLS. The tenant is the group: the application role
  sees and writes the rows of ``app.group_id`` only while ``app.user_id`` is an active member of
  it; an empty or missing setting is NULL and matches nothing (``app_current_group_id``). The raw
  ``state`` (secrets of the players) is read by the server process only; every answer is built
  from the engine's ``view``. ``state`` is bounded by a CHECK. No history table: a room is deleted
  24 hours after its last change by the service.
- ``games_allowed()``: may the caller of the session open a room. True while ``billing_enforced()``
  is off, otherwise only with the chat right in the group of the session (own purchase, a grant
  of the group or a running gift: ``entitlement_active_in``). The INSERT policy requires it.
  Joining, playing and leaving are not gated.
- The host is a member of the group; the composite key keeps the reference inside the group.

The downgrade drops the table (and with it every room) and the function.

Revision ID: 0025_games
Revises: 0024_gift_codes
"""

from alembic import op

revision = "0025_games"
down_revision = "0024_gift_codes"
branch_labels = None
depends_on = None

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"
# The state of a room is JSON of the engine: 256 KiB at most.
MAX_STATE_BYTES = 256 * 1024

_TENANT = "group_id = app_current_group_id() AND (SELECT app_is_group_member())"


def upgrade() -> None:
    op.execute(
        "CREATE FUNCTION public.games_allowed() RETURNS boolean LANGUAGE sql STABLE "
        f"{_DEFINER} AS $fn$ "
        "SELECT NOT public.billing_enforced() "
        "OR public.entitlement_active_in("
        "public.app_current_user_id(), 'chat', public.app_current_group_id()) $fn$"
    )
    op.execute("REVOKE ALL ON FUNCTION public.games_allowed() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.games_allowed() TO opendong_app")

    op.execute(
        "CREATE TABLE game_rooms ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL REFERENCES groups (id) ON DELETE CASCADE, "
        "game text NOT NULL CHECK (char_length(game) BETWEEN 1 AND 32), "
        "level text NOT NULL CHECK (level IN ('family', 'friends')), "
        "status text NOT NULL DEFAULT 'lobby' CHECK (status IN ('lobby', 'playing', 'finished')), "
        "host_person_id uuid NOT NULL, "
        "players jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(players) = 'array'), "
        "options jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(options) = 'object'), "
        "state jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(state) = 'object' "
        f"AND octet_length(state::text) <= {MAX_STATE_BYTES}), "
        "recent_actions jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(recent_actions) = 'array' "
        "AND jsonb_array_length(recent_actions) <= 50), "
        "rev bigint NOT NULL DEFAULT 1 CHECK (rev >= 1), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "updated_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT game_rooms_host FOREIGN KEY (group_id, host_person_id) "
        "REFERENCES group_people (group_id, id))"
    )
    op.execute("CREATE INDEX game_rooms_group ON game_rooms (group_id, created_at DESC, id)")
    op.execute("CREATE INDEX game_rooms_touched ON game_rooms (group_id, updated_at)")
    op.execute("ALTER TABLE game_rooms ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE game_rooms FORCE ROW LEVEL SECURITY")
    # FORCE applies RLS to the owner too; the owner policy is for maintenance and the migration.
    op.execute(
        "CREATE POLICY game_rooms_owner ON game_rooms TO opendong_owner "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY game_rooms_select ON game_rooms FOR SELECT TO opendong_app "
        f"USING ({_TENANT})"
    )
    op.execute(
        "CREATE POLICY game_rooms_insert ON game_rooms FOR INSERT TO opendong_app "
        f"WITH CHECK ({_TENANT} AND (SELECT games_allowed()))"
    )
    op.execute(
        "CREATE POLICY game_rooms_update ON game_rooms FOR UPDATE TO opendong_app "
        f"USING ({_TENANT}) WITH CHECK ({_TENANT})"
    )
    op.execute(
        "CREATE POLICY game_rooms_delete ON game_rooms FOR DELETE TO opendong_app "
        f"USING ({_TENANT})"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON game_rooms TO opendong_app")


def downgrade() -> None:
    # The table first: its insert policy depends on games_allowed().
    op.execute("DROP TABLE game_rooms")
    op.execute("DROP FUNCTION public.games_allowed()")
