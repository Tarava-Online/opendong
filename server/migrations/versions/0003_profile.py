"""Outbox of stored objects that must be deleted (avatars of replaced or deleted accounts).

A request writes the key of a dead object here in the same transaction that stops pointing to
it, so a failing object store or a crash after the commit cannot lose track of a photo.

``opendong_app`` may only INSERT. It cannot read, change or delete rows of the table. The
background sweeper runs with the same application role and reaches the rows only through three
narrow SECURITY DEFINER functions, so the running API never needs the owner's credentials (the
owner can alter the schema and switch RLS off). ``object_delete_pending`` never returns a key
that a user row still points to: it drops such a row instead. So the app role can learn only
keys of dead objects (the table has no user id), and a wrong or hostile entry cannot make the
sweeper delete a photo in use.

Run as ``opendong_owner``. The downgrade drops the table and with it any pending keys.

Revision ID: 0003_profile
Revises: 0002_auth
"""

from alembic import op

revision = "0003_profile"
down_revision = "0002_auth"
branch_labels = None
depends_on = None

FUNCTIONS = (
    "object_delete_pending(integer)",
    "object_delete_done(text)",
    "object_delete_failed(text)",
)


def upgrade() -> None:
    op.execute(
        "CREATE TABLE pending_object_deletes ("
        "key text PRIMARY KEY, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "attempts integer NOT NULL DEFAULT 0, "
        "last_attempt_at timestamptz)"
    )
    op.execute("ALTER TABLE pending_object_deletes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE pending_object_deletes FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY pending_object_deletes_owner ON pending_object_deletes "
        "TO opendong_owner USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY pending_object_deletes_app ON pending_object_deletes "
        "FOR INSERT TO opendong_app WITH CHECK (true)"
    )
    op.execute("GRANT INSERT ON pending_object_deletes TO opendong_app")
    # For the "is this key still in use" check.
    op.execute("CREATE INDEX users_avatar_key ON users (avatar_key) WHERE avatar_key IS NOT NULL")

    # Never tried first, then the least recently tried, so failing keys cannot starve others.
    op.execute(
        "CREATE FUNCTION object_delete_pending(p_limit integer) RETURNS SETOF text "
        "LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$ "
        "DELETE FROM public.pending_object_deletes p WHERE EXISTS "
        "(SELECT 1 FROM public.users u WHERE u.avatar_key = p.key); "
        "SELECT p.key FROM public.pending_object_deletes p "
        "ORDER BY p.last_attempt_at NULLS FIRST, p.created_at "
        "LIMIT LEAST(GREATEST(p_limit, 0), 100) $$"
    )
    op.execute(
        "CREATE FUNCTION object_delete_done(p_key text) RETURNS void "
        "LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$ "
        "DELETE FROM public.pending_object_deletes WHERE key = p_key $$"
    )
    op.execute(
        "CREATE FUNCTION object_delete_failed(p_key text) RETURNS void "
        "LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$ "
        "UPDATE public.pending_object_deletes "
        "SET attempts = attempts + 1, last_attempt_at = now() WHERE key = p_key $$"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO opendong_app")


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP INDEX users_avatar_key")
    op.execute("DROP TABLE pending_object_deletes")
