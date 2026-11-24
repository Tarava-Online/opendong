"""Base: tenant helper functions and the rls_probe demo table.

Revision ID: 0001_base
Revises:
"""

from alembic import op

revision = "0001_base"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # An empty or missing setting yields NULL, and NULL never equals anything.
    op.execute(
        "CREATE FUNCTION app_current_user_id() RETURNS uuid LANGUAGE sql STABLE AS "
        "$$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$"
    )
    op.execute(
        "CREATE FUNCTION app_current_group_id() RETURNS uuid LANGUAGE sql STABLE AS "
        "$$ SELECT NULLIF(current_setting('app.group_id', true), '')::uuid $$"
    )

    # Demo table that proves the RLS pattern; later epics drop it.
    op.execute(
        "CREATE TABLE rls_probe ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL, "
        "note text)"
    )
    op.execute("ALTER TABLE rls_probe ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE rls_probe FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY rls_probe_group ON rls_probe "
        "USING (group_id = app_current_group_id()) "
        "WITH CHECK (group_id = app_current_group_id())"
    )
    # The role must already exist (operators create it, see README).
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON rls_probe TO opendong_app")


def downgrade() -> None:
    op.execute("DROP TABLE rls_probe")  # also drops its policy and grants
    op.execute("DROP FUNCTION app_current_group_id()")
    op.execute("DROP FUNCTION app_current_user_id()")
