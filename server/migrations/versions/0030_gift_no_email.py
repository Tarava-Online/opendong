"""A gift code no longer needs a verified email address.

Email is optional now and a throwaway address passes the check, so it guarded nothing and kept out
the accounts that have no address. ``gift_redeem(text)`` loses two things and nothing else:

- the ``email_not_verified`` answer (the account needs an address that is confirmed), and
- the "address belongs to several accounts" judgement, which only existed for that address.

Every other judgement stays, in the same order: not an active member (``not_found``), a deleted
account, the switch off, an unknown, stopped or expired code, one use per account
(``account_used``), one per group (``group_used``), a running gift (``active``), the number of
groups of the code (``used_up``). A deleted account of the session now gets ``not_found``, as it
does for the other functions of the session.

``gift_state()`` is not touched: its ``can_redeem`` never depended on the address (0024).

``CREATE OR REPLACE`` with an unchanged signature and return type keeps the owner
(``opendong_owner``), ``SECURITY DEFINER``, the ``search_path`` (``pg_temp`` last) and the grants;
they are written again below exactly as 0024 does, so the end state does not depend on that.
The downgrade puts the body of 0024 back.

Run as ``opendong_owner``.

Revision ID: 0030_gift_no_email
Revises: 0029_adult_confirmation
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0030_gift_no_email"
down_revision = "0029_adult_confirmation"
branch_labels = None
depends_on = None

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"
_READ_COMMITTED = """  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;"""
_IN_FORCE = "g.revoked_at IS NULL AND (g.valid_until IS NULL OR now() < g.valid_until)"

_HEAD = f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_user uuid := public.app_current_user_id();
  v_code public.gift_codes%ROWTYPE;
  v_used public.gift_redemptions%ROWTYPE;
  v_until timestamptz;
  v_chat uuid;
  v_media uuid;
BEGIN
{_READ_COMMITTED}
  IF public.app_current_person_id() IS NULL THEN
    RETURN 'not_found';
  END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  IF public.app_current_person_id() IS NULL THEN
    RETURN 'not_found';
  END IF;
"""

# Of 0024.
_EMAIL_CHECK = """  IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = v_user
      AND u.deleted_at IS NULL AND u.email IS NOT NULL AND u.email_verified_at IS NOT NULL) THEN
    RETURN 'email_not_verified';
  END IF;
"""
# Of 0030: the account must still exist; its address does not matter.
_ACCOUNT_CHECK = """  IF NOT EXISTS (SELECT 1 FROM public.users u
      WHERE u.id = v_user AND u.deleted_at IS NULL) THEN
    RETURN 'not_found';
  END IF;
"""

_SWITCH_AND_CODE = """  -- A gift means nothing while the switch is off,
  -- so it must not use up a place.
  IF NOT public.billing_enforced() THEN
    RETURN 'invalid';
  END IF;
  SELECT * INTO v_code FROM public.gift_codes c WHERE c.code = p_code FOR UPDATE;
  IF NOT FOUND OR v_code.stopped_at IS NOT NULL OR now() >= v_code.redeem_until THEN
    RETURN 'invalid';
  END IF;
  SELECT * INTO v_used FROM public.gift_redemptions r
    WHERE r.code_id = v_code.id AND r.user_id = v_user;
  IF FOUND THEN
    IF v_used.group_id IS DISTINCT FROM v_group THEN
      RETURN 'account_used';
    END IF;
    IF EXISTS (SELECT 1 FROM public.entitlement_grants g
        WHERE g.id = v_used.media_grant_id AND g.revoked_at IS NULL) THEN
      RETURN 'replay';
    END IF;
    RETURN 'group_used';
  END IF;
"""

# Of 0024.
_SAME_ADDRESS = """  -- An address may belong to several accounts. Only one of them uses the code.
  IF EXISTS (SELECT 1 FROM public.gift_redemptions r JOIN public.users o ON o.id = r.user_id
      JOIN public.users me ON me.id = v_user AND lower(me.email) = lower(o.email)
      WHERE r.code_id = v_code.id AND o.email_verified_at IS NOT NULL) THEN
    RETURN 'account_used';
  END IF;
"""

_TAIL = f"""  IF EXISTS (SELECT 1 FROM public.gift_redemptions r
      WHERE r.code_id = v_code.id AND r.group_id = v_group) THEN
    RETURN 'group_used';
  END IF;
  IF EXISTS (SELECT 1 FROM public.entitlement_grants g
      WHERE g.group_id = v_group AND g.max_photos IS NOT NULL AND {_IN_FORCE}) THEN
    RETURN 'active';
  END IF;
  IF (SELECT count(*) FROM public.gift_redemptions r WHERE r.code_id = v_code.id)
      >= v_code.max_groups THEN
    RETURN 'used_up';
  END IF;
  v_until := now() + make_interval(days => v_code.valid_days);
  INSERT INTO public.entitlement_grants (kind, group_id, reason, granted_by, valid_until)
    VALUES ('chat', v_group, 'gift code', 'gift', v_until) RETURNING id INTO v_chat;
  INSERT INTO public.entitlement_grants
      (kind, group_id, reason, granted_by, valid_until, max_photos, max_bytes)
    VALUES ('media', v_group, 'gift code', 'gift', v_until, v_code.max_photos, v_code.max_bytes)
    RETURNING id INTO v_media;
  INSERT INTO public.gift_redemptions (code_id, group_id, user_id, chat_grant_id, media_grant_id)
    VALUES (v_code.id, v_group, v_user, v_chat, v_media);
  RETURN 'created';
END"""

_NEW = _HEAD + _ACCOUNT_CHECK + _SWITCH_AND_CODE + _TAIL
_OLD = _HEAD + _EMAIL_CHECK + _SWITCH_AND_CODE + _SAME_ADDRESS + _TAIL


def _replace(body: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION public.gift_redeem(p_code text) RETURNS text "
        f"LANGUAGE plpgsql {_DEFINER} AS $fn${body}$fn$"
    )
    op.execute("REVOKE ALL ON FUNCTION public.gift_redeem(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.gift_redeem(text) TO opendong_app")


def upgrade() -> None:
    _replace(_NEW)


def downgrade() -> None:
    _replace(_OLD)
