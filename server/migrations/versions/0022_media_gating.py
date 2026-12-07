"""Media gating by entitlements (ADR-0011, "Media rules"; DONG-106 second half): the database half.

Run as ``opendong_owner``. The number is provisional: the commander renumbers at merge time if
another migration lands first.

**What is gated.** Uploading a shared file (ADR-0009) or a chat image needs an active ``media``
entitlement of the uploader. Neither upload path exists on main yet (the chat message has no
attachment, the shared files are on the unmerged ``feat/event-files-*`` branches); avatars, event
covers and receipt photos are free by the ADR and are not touched. So this migration delivers the
one copy of the rule and nothing else: the branch that adds the first gated upload calls it
(see "How a path calls it"). Reading and downloading existing media are never gated.

**One copy of the rule, in SQL**, mirroring ``chat_gate_reason`` of 0020:

* ``media_gate_reason(event, user)``: NULL (money does not stop ``user`` from uploading in that
  event), ``locked`` (no such event) or ``not_paid`` (``user`` holds no active ``media``
  entitlement in that event). The owner calls it; the application role cannot. With enforcement
  off (``billing_enforced()``, the row of ``billing_config``, default off) it answers NULL for
  every event and user, so nothing is gated and behaviour is unchanged.
* ``media_upload_reason(event)``: the same answer for the caller of the session (the user and the
  group of the ``app.user_id`` and ``app.group_id`` settings, which are NULL when empty or unset).
  This is what the application runs. It answers ``locked`` when the caller is not an active member
  of the event's own group who can see the event, so an event of another tenant is
  indistinguishable from one that does not exist and nothing about entitlements leaks.

**Entitlement.** A purchase (source ``bazaar``) or a grant of the user, active while
``valid_until`` is in the future (a media purchase always has one; a grant may have none). A group
grant counts only inside the events of its own group (owner decision 2026-12-06, the same scoping
as chat): ``entitlement_active_in(user, 'media', event.group_id)`` of 0020, which also requires the
user to be an active member of the group for a group grant and ignores a deleted account.

**Guest exception (DONG-113).** Not built. The place for it is ``media_gate_reason`` only: an
account invited to this one event without joining the group will be exempt from ``not_paid``
there (and, by ADR-0011 open question 6, only while the organizer or a group grant holds an active
``media`` entitlement). Nothing exists for it yet, so there is no code.

**How a path calls it.** The event files branch calls ``SELECT media_upload_reason(:event)`` in the
session of the upload, before it stores anything, and refuses the upload when the answer is not
NULL (``app.billing.media_gate.media_gate_reason`` is the Python adapter). The day 15 deletion
after a lapse is out of scope (``BILLING_DELETE_ENABLED`` stays off).

Both functions are SECURITY DEFINER with ``search_path = pg_catalog, public, pg_temp`` (``pg_temp``
last) and no PUBLIC execution; only ``media_upload_reason`` is granted to ``opendong_app``. No
table or column privilege changes: the functions read tables as their owner.

The downgrade drops both functions (nothing depends on them).

Revision ID: 0022_media_gating
Revises: 0021_chat_gating_followup
"""

from alembic import op

revision = "0022_media_gating"
down_revision = "0021_chat_gating_followup"
branch_labels = None
depends_on = None

APP = "opendong_app"
OWNER = "opendong_owner"

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"

# (signature, executable by the application), in the order of creation.
FUNCTIONS = (
    ("media_gate_reason(uuid, uuid)", False),
    ("media_upload_reason(uuid)", True),
)

# THE rule. NULL: money does not stop p_user (also with enforcement off). 'locked': the event does
# not exist. 'not_paid': p_user holds no active media entitlement that counts in the event's group.
# Guest exception (DONG-113): goes here, and only here.
_GATE_REASON = """
  SELECT CASE
    WHEN NOT public.billing_enforced() THEN NULL
    WHEN x.group_id IS NULL THEN 'locked'
    WHEN NOT public.entitlement_active_in(p_user, 'media', x.group_id) THEN 'not_paid'
  END
  FROM (SELECT 1) one
  LEFT JOIN LATERAL (
    SELECT e.group_id FROM public.events e WHERE e.id = p_event
  ) x ON true"""

# The application's entry: the caller is the user of the session. The event must be one the caller
# can see as an active member of the session's group; anything else is 'locked', the answer for an
# event that does not exist. With enforcement off the answer is NULL before anything is read.
_UPLOAD_REASON = """
  SELECT CASE
    WHEN NOT public.billing_enforced() THEN NULL
    WHEN NOT EXISTS (
      SELECT 1 FROM public.events e
      JOIN public.group_people me ON me.group_id = e.group_id
        AND me.user_id = public.app_current_user_id() AND me.kind = 'member'
        AND me.left_at IS NULL
      WHERE e.id = p_event AND e.group_id = public.app_current_group_id()
        AND public.event_visible_to(e.id, me.user_id)
    ) THEN 'locked'
    ELSE public.media_gate_reason(p_event, public.app_current_user_id())
  END"""


def upgrade() -> None:
    op.execute(
        "CREATE FUNCTION public.media_gate_reason(p_event uuid, p_user uuid) RETURNS text "
        f"LANGUAGE sql STABLE {_DEFINER} AS $fn${_GATE_REASON}$fn$"
    )
    op.execute(
        "CREATE FUNCTION public.media_upload_reason(p_event uuid) RETURNS text "
        f"LANGUAGE sql STABLE {_DEFINER} AS $fn${_UPLOAD_REASON}$fn$"
    )
    for signature, for_app in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {APP}")
        else:
            op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM {APP}")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {OWNER}")


def downgrade() -> None:
    for signature, _ in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION public.{signature}")
