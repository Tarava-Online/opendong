"""A per-user confirmation that the person is an adult, kept on the server.

``users.adult_confirmed_at`` is NULL until the user confirms and then holds the time of the first
confirmation. The application role already has ``SELECT, UPDATE`` on the whole of ``users``
(0002) and the ``users_app`` policy limits it to the row of ``app.user_id``, so the new column
needs no grant of its own: a user reads and writes only their own flag.

The games need to know whether *other* members of a room have confirmed (to start an adult room),
and the policy hides their rows. ``games_adult_confirmed(uuid[])`` answers that and nothing more:
of the user ids it is given, it returns those that are active members of the group of the
request, have not deleted their account and have confirmed. It returns nothing when the caller is
not an active member of that group. It never reveals when anyone confirmed, nor who is not a
member. Executable by ``opendong_app`` alone, like ``games_allowed``.

Run as ``opendong_owner``. The downgrade drops the function and the column.

Revision ID: 0029_adult_confirmation
Revises: 0028_games
"""

from alembic import op

# ruff: noqa: S608 - every statement is built only from the constants of this file.

revision = "0029_adult_confirmation"
down_revision = "0028_games"
branch_labels = None
depends_on = None

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN adult_confirmed_at timestamptz")
    op.execute(
        "CREATE FUNCTION public.games_adult_confirmed(p_users uuid[]) RETURNS SETOF uuid "
        f"LANGUAGE sql STABLE {_DEFINER} AS $fn$ "
        "SELECT u.id FROM public.users u "
        "WHERE (SELECT public.app_is_group_member()) "
        "AND u.id = ANY (p_users) "
        "AND u.deleted_at IS NULL AND u.adult_confirmed_at IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM public.group_people p "
        "WHERE p.group_id = public.app_current_group_id() AND p.user_id = u.id "
        "AND p.kind = 'member' AND p.left_at IS NULL) $fn$"
    )
    op.execute("REVOKE ALL ON FUNCTION public.games_adult_confirmed(uuid[]) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.games_adult_confirmed(uuid[]) TO opendong_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.games_adult_confirmed(uuid[])")
    op.execute("ALTER TABLE users DROP COLUMN adult_confirmed_at")
