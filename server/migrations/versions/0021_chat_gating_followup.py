"""Chat gating follow-up (DONG-106, LOW finding L1 of the review of PR 54).

``chat_unlock_member_left`` (the ``group_people`` trigger of 0020) reads the events of the
group's member and stores an unlock for each. It read them in id order but did not lock them, so an
organizer change on one of those events (which does not take ``locked_roster`` first) could run
between the read and the write and the two transactions could wait for each other. The loop now
locks the events with ``ORDER BY e.id FOR UPDATE OF e``: every transaction that touches several of
them takes the locks in the same order, and a single organizer change waits instead of crossing.

Only the body changes. ``CREATE OR REPLACE`` keeps the owner, the grants (no PUBLIC, no
application role, execute for ``opendong_owner``) and the table level privileges; the
attributes (SECURITY DEFINER, plpgsql, VOLATILE and ``search_path`` with ``pg_temp`` last) are
written out again exactly as 0020 wrote them. The downgrade puts the body of 0020 back.

The number is provisional: the commander renumbers at merge time if another migration lands first.
"""

from alembic import op

revision = "0021_chat_gating_followup"
down_revision = "0020_chat_gating"
branch_labels = None
depends_on = None

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"

# The body of 0020, unchanged: restored by the downgrade.
_MEMBER_LEFT_0020 = """
DECLARE
  v_event uuid;
BEGIN
  IF NOT public.billing_enforced() THEN
    RETURN NEW;
  END IF;
  FOR v_event IN
    SELECT e.id FROM public.events e
    WHERE e.group_id = OLD.group_id AND e.organizer_person_id = OLD.id
      AND e.status <> 'cancelled'
    ORDER BY e.id
  LOOP
    PERFORM public.chat_unlock_store(v_event, OLD.user_id);
  END LOOP;
  RETURN NEW;
END"""

# The events are locked in id order before an unlock is stored for any of them.
_MEMBER_LEFT_0021 = """
DECLARE
  v_event uuid;
BEGIN
  IF NOT public.billing_enforced() THEN
    RETURN NEW;
  END IF;
  FOR v_event IN
    SELECT e.id FROM public.events e
    WHERE e.group_id = OLD.group_id AND e.organizer_person_id = OLD.id
      AND e.status <> 'cancelled'
    ORDER BY e.id
    FOR UPDATE OF e
  LOOP
    PERFORM public.chat_unlock_store(v_event, OLD.user_id);
  END LOOP;
  RETURN NEW;
END"""


def _replace(body: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION public.chat_unlock_member_left() RETURNS trigger "
        f"LANGUAGE plpgsql VOLATILE {_DEFINER} AS $fn${body}$fn$"
    )


def upgrade() -> None:
    _replace(_MEMBER_LEFT_0021)


def downgrade() -> None:
    _replace(_MEMBER_LEFT_0020)
