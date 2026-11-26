"""The effective bearer of any attending person sees the event (ADR-0005, amended 2026-11-26).

Run as ``opendong_owner``. Replaces ``app_can_see_event()`` of 0005_events: visibility rule 3
covered the bearer of an attending dependent only and now covers the bearer of any attending
person, member or dependent. Signature, rules 1 and 2 and "was published" are unchanged. The
downgrade restores the 0005 body.

Revision ID: 0006_event_bearer_visibility
Revises: 0005_events
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0006_event_bearer_visibility"
down_revision = "0005_events"
branch_labels = None
depends_on = None

SIGNATURE = "app_can_see_event(uuid)"

# Rules 2 and 3 for one attendance: the caller attends, or is its effective bearer (the snapshot,
# else the override, else the live value).
_ANY_BEARER = (
    "(a.person_id = me.id "
    "OR COALESCE(a.bearer_person_id_snapshot, a.bearer_override_person_id, "
    "p.bearer_person_id) = me.id)"
)
# The same as 0005_events has it.
_DEPENDENT_BEARER = (
    "(a.person_id = me.id OR (p.kind = 'dependent' "
    "AND COALESCE(a.bearer_person_id_snapshot, a.bearer_override_person_id, "
    "p.bearer_person_id) = me.id))"
)


def _replace_function(attendance: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION app_can_see_event(p_event_id uuid) RETURNS boolean "
        "LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$ "
        "SELECT EXISTS (SELECT 1 FROM public.events e "
        "JOIN public.group_people me ON me.group_id = e.group_id "
        "AND me.user_id = public.app_current_user_id() "
        "AND me.kind = 'member' AND me.left_at IS NULL "
        "WHERE e.id = p_event_id AND e.group_id = public.app_current_group_id() "
        "AND public.app_is_group_member() "
        "AND (e.organizer_person_id = me.id OR (e.published_at IS NOT NULL AND EXISTS ("
        "SELECT 1 FROM public.event_attendees a "
        "JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id "
        f"WHERE a.event_id = e.id AND {attendance})))) $$"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO opendong_app")


def upgrade() -> None:
    _replace_function(_ANY_BEARER)


def downgrade() -> None:
    _replace_function(_DEPENDENT_BEARER)
