"""Auth: users, sessions, refresh_tokens with forced RLS, plus four SECURITY DEFINER lookups.

Design: docs/adr/0002-auth-without-sms.md, amended by docs/adr/0003-email-recovery.md (verified
email instead of a recovery code). Run as ``opendong_owner``.

Revision ID: 0002_auth
Revises: 0001_base
"""

from alembic import op

revision = "0002_auth"
down_revision = "0001_base"
branch_labels = None
depends_on = None

TABLES = ("users", "sessions", "refresh_tokens")
FUNCTIONS = (
    "auth_signup(text, text, text)",
    "auth_login_lookup(text)",
    "auth_recovery_lookup(text)",
    "auth_refresh_lookup(bytea)",
)


def upgrade() -> None:
    op.execute(
        "CREATE TABLE users ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "phone_e164 text, "
        "password_hash text, "
        "display_name text, "
        "email text, "
        "email_verified_at timestamptz, "
        "pending_email text, "
        "avatar_key text, "
        "payment_card text, "
        "iban text, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "updated_at timestamptz NOT NULL DEFAULT now(), "
        "password_changed_at timestamptz NOT NULL DEFAULT now(), "
        "deleted_at timestamptz, "
        # Deletion erases the personal columns; a live account must have them all.
        "CONSTRAINT users_live_has_credentials CHECK (deleted_at IS NOT NULL OR ("
        "phone_e164 IS NOT NULL AND password_hash IS NOT NULL "
        "AND display_name IS NOT NULL)))"
    )
    op.execute(
        "CREATE UNIQUE INDEX users_phone_active ON users (phone_e164) WHERE deleted_at IS NULL"
    )
    op.execute(
        "CREATE TABLE sessions ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "user_id uuid NOT NULL REFERENCES users (id), "
        "device_id uuid NOT NULL, "
        "device_name text NOT NULL, "
        "platform text NOT NULL CHECK (platform IN ('android')), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "last_seen_at timestamptz NOT NULL DEFAULT now(), "
        "revoked_at timestamptz, "
        "revoke_reason text)"
    )
    op.execute(
        "CREATE UNIQUE INDEX sessions_active_device ON sessions (user_id, device_id) "
        "WHERE revoked_at IS NULL"
    )
    op.execute(
        "CREATE TABLE refresh_tokens ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "session_id uuid NOT NULL REFERENCES sessions (id) ON DELETE CASCADE, "
        "user_id uuid NOT NULL REFERENCES users (id), "
        "token_hash bytea NOT NULL UNIQUE, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "expires_at timestamptz NOT NULL, "
        "used_at timestamptz, "
        "replaced_by uuid)"
    )
    op.execute("CREATE INDEX refresh_tokens_session ON refresh_tokens (session_id)")

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )
    owner_column = {"users": "id", "sessions": "user_id", "refresh_tokens": "user_id"}
    for table, column in owner_column.items():
        # An unset or empty app.user_id is NULL (NULLIF helper) and matches no row.
        op.execute(
            f"CREATE POLICY {table}_app ON {table} TO opendong_app "
            f"USING ({column} = app_current_user_id()) "
            f"WITH CHECK ({column} = app_current_user_id())"
        )

    # Table-level grants only. No INSERT/DELETE on users: accounts are created by auth_signup.
    op.execute("GRANT SELECT, UPDATE ON users TO opendong_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON sessions TO opendong_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON refresh_tokens TO opendong_app")

    op.execute(
        "CREATE FUNCTION auth_signup(p_phone text, p_password_hash text, "
        "p_display_name text) RETURNS uuid LANGUAGE sql SECURITY DEFINER "
        "SET search_path = pg_catalog, public AS $$ "
        "INSERT INTO public.users (phone_e164, password_hash, display_name) "
        "VALUES (p_phone, p_password_hash, p_display_name) "
        "ON CONFLICT (phone_e164) WHERE deleted_at IS NULL DO NOTHING RETURNING id $$"
    )
    op.execute(
        "CREATE FUNCTION auth_login_lookup(p_phone text) "
        "RETURNS TABLE (user_id uuid, password_hash text) LANGUAGE sql SECURITY DEFINER "
        "SET search_path = pg_catalog, public AS $$ "
        "SELECT u.id, u.password_hash FROM public.users u "
        "WHERE u.phone_e164 = p_phone AND u.deleted_at IS NULL $$"
    )
    op.execute(
        "CREATE FUNCTION auth_recovery_lookup(p_phone text) "
        "RETURNS TABLE (user_id uuid, email text) LANGUAGE sql SECURITY DEFINER "
        "SET search_path = pg_catalog, public AS $$ "
        "SELECT u.id, u.email FROM public.users u "
        "WHERE u.phone_e164 = p_phone AND u.deleted_at IS NULL "
        "AND u.email_verified_at IS NOT NULL AND u.email IS NOT NULL $$"
    )
    op.execute(
        "CREATE FUNCTION auth_refresh_lookup(p_token_hash bytea) "
        "RETURNS TABLE (token_id uuid, session_id uuid, user_id uuid, device_id uuid, "
        "expires_at timestamptz, used_at timestamptz, replaced_by uuid, "
        "session_revoked_at timestamptz, user_deleted_at timestamptz) "
        "LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$ "
        "SELECT t.id, t.session_id, t.user_id, s.device_id, t.expires_at, t.used_at, "
        "t.replaced_by, s.revoked_at, u.deleted_at "
        "FROM public.refresh_tokens t "
        "JOIN public.sessions s ON s.id = t.session_id "
        "JOIN public.users u ON u.id = t.user_id "
        "WHERE t.token_hash = p_token_hash $$"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO opendong_app")


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP TABLE refresh_tokens")  # also drops policies, grants and indexes
    op.execute("DROP TABLE sessions")
    op.execute("DROP TABLE users")
