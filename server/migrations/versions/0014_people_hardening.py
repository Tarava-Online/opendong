"""A person who has left stays gone (ADR-0007, "Leaving, removal, account deletion").

``group_people_open_state_guard`` (0013) judges only the step from an active row to a left one.
A direct UPDATE could clear ``left_at`` and set it again later, and the second step would be
judged against the state of that day, not of the day the person left. The two writers of the
service only ever set ``left_at`` on an active row, so no legitimate path has to change a value
that is already set; this trigger refuses that for every role through DML. (The table owner can
still drop or disable a trigger, and a superuser can skip it with session_replication_role, as
with every guard of this schema.)

- ``group_people_left_is_final()`` is an invoker trigger function. It reads no table; its search
  path is pinned all the same, with ``pg_temp`` last (an invoker function is also reachable
  through a temporary object of the caller).
- ``group_people_left_is_final`` fires before every UPDATE that changes a ``left_at`` which is
  already set. It has no column list (a change by any means is a change, as in 0011), so a
  later BEFORE trigger that rewrites ``left_at`` is judged as well. Setting a value on an active
  row, or writing the same value again, is not affected. The API cannot reach it; the name is
  not mapped (no API error).
- Account deletion keeps counting only the active rows (owner decision 2026-12-02): a person
  who has left can call nothing, so a later balance on that row could never be cleared.

No data changes, so the downgrade only drops the trigger and the function.

Revision ID: 0014_people_hardening
Revises: 0013_settlement_access
"""

from alembic import op

revision = "0014_people_hardening"
down_revision = "0013_settlement_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
CREATE FUNCTION public.group_people_left_is_final() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp
AS $fn$
BEGIN
  RAISE EXCEPTION 'a person who has left cannot change the time of leaving'
    USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_left_is_final';
END
$fn$"""
    )
    op.execute("REVOKE ALL ON FUNCTION public.group_people_left_is_final() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER group_people_left_is_final BEFORE UPDATE ON group_people "
        "FOR EACH ROW WHEN (OLD.left_at IS NOT NULL AND NEW.left_at IS DISTINCT FROM OLD.left_at) "
        "EXECUTE FUNCTION public.group_people_left_is_final()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER group_people_left_is_final ON group_people")
    op.execute("DROP FUNCTION public.group_people_left_is_final()")
