"""Paid modules on Cafe Bazaar, the database half: intents, purchases, grants, entitlements.

Design: docs/adr/0011-paid-modules-bazaar.md ("Entitlements", "Purchase flow", "Grants", "Data
model"). Run as ``opendong_owner``. The number is provisional: the commander renumbers this
revision at merge time if another migration lands first.

Three tables, all with forced RLS, **one policy for the owner and no policy and no grant for the
application role**. The application reaches them only through the SECURITY DEFINER functions
below, which run as the owner and so pass the owner policy. The server CLI (a later task) runs
as ``opendong_owner`` with no session user and reads all three tables, inserts grants and sets
``revoked_at`` straight through the same policy.

- ``billing_intents``: the single-use purchase payload, stored as its SHA-256 only. Valid 15
  minutes. ``billing_intent_consume`` does **not** enforce single use or the expiry: a restore
  after a reinstall re-sends a used payload, and the token binding is the real protection.
  ``billing_intent_create`` deletes the account's unused intents that expired over a day ago.
- ``billing_purchases``: one row per Bazaar token. ``purchase_token`` is the plain token, kept
  because Bazaar has to be asked again. It lives in this table only and leaves the database
  through ``billing_purchase_due`` (the caller's own rows) and the owner-only
  ``billing_sweep_due`` (see below); no other function the application may call returns it, and
  none puts it in an error message. ``valid_until`` is null for ``chat`` and set for
  ``media``. ``linked_token`` is Bazaar's ``linkedSubscriptionToken`` of a renewal token (the
  first token or the previous one: still to be verified with real calls). The server stores it
  only from the active-subscriptions fallback and asks Bazaar about it as the first token; it is
  not unique (it names a family of renewals).
- ``entitlement_grants``: a free entitlement for one account or for a whole group, covering every
  current **and future** active member of the group. Created and revoked by the server CLI; the
  application role has no function that touches it.

``entitlement_active(user, kind)`` answers for **any** user id (a member's session asks about the
event organizer). It reveals one boolean and nothing else. The enforcement switch is not in this
migration (``0020_chat_gating`` adds ``billing_config`` and ``billing_enforced()``).

Every other function takes the user as an argument and refuses (SQLSTATE 42501) unless it equals
``app_current_user_id()`` (an unset or empty ``app.user_id`` is NULL there, since 0001, and
matches nothing) and the account is not deleted. So the session of account B can neither read,
list, bind nor refresh the rows of account A, whatever the application passes.

The binding rules are in ``billing_purchase_bind``. A token or linked token that belongs to
another account raises SQLSTATE ``OD409`` with the message ``billing_token_conflict``; the
application maps it to HTTP 409. The message carries no token and no user id.

Users are soft-deleted. An AFTER UPDATE OF deleted_at trigger on ``users`` removes the
account's purchases, intents and user grants in the same transaction, so the person can create a
new account and bind the same Bazaar token again.

``billing_purchase_tokens`` holds every token of a subscription family (the first one, each
renewal, each restored one): ``billing_purchase_bind`` stores them and checks the conflict
against them, so a renewal token of account A cannot be bound by account B, with or without a
linked token. ``billing_purchase_due`` returns the first token of the subscription (the linked token
of a row created from a renewal, else the row's own token), the only one the Bazaar status API
answers for. Like the other tables it has forced RLS, the owner policy
and no privilege for the application role.

**The refund sweep** (``python -m app.billing.cli sweep``, owner only) asks Bazaar about the
purchases that are due, whatever the account, so a refund is noticed without the app. It uses
functions that ``opendong_owner`` alone may execute (no PUBLIC, not ``opendong_app``):
``billing_sweep_due(limit)`` (the only function besides ``billing_purchase_due`` that returns a
token, and it returns the user id too), ``billing_sweep_refresh(...)`` and the internal
``billing_refresh_apply(...)``, which holds the refresh rules once (a refund is final, a
subscription never extends past the ``valid_until`` Bazaar returned, ``active`` only while that
is in the future) and is called by ``billing_purchase_refresh`` (the app) and
``billing_sweep_refresh`` alike. The due rules are in one helper, ``billing_purchase_is_due``,
used by ``billing_purchase_due`` (the app's refresh) and ``billing_sweep_due`` alike. The
application role has no function that returns the token of another account.

The downgrade drops the objects and refuses (and changes nothing) while a purchase exists or a
grant is neither revoked nor expired.

Revision ID: 0019_billing
Revises: 0018_chat
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0019_billing"
down_revision = "0018_chat"
branch_labels = None
depends_on = None

TABLES = ("billing_intents", "billing_purchases", "billing_purchase_tokens", "entitlement_grants")

# (signature, executable by the application)
FUNCTIONS = (
    ("billing_assert_caller(uuid, boolean)", False),
    ("billing_purchase_is_due(text, text, timestamptz, timestamptz, timestamptz)", False),
    ("billing_refresh_apply(uuid, uuid, timestamptz, text, timestamptz, timestamptz)", False),
    ("entitlement_active(uuid, text)", True),
    ("billing_intent_create(uuid, text, bytea)", True),
    ("billing_intent_consume(uuid, text, bytea)", True),
    ("billing_purchase_bind(uuid, text, text, text, text, timestamptz, timestamptz)", True),
    ("billing_purchase_list(uuid)", True),
    ("billing_purchase_due(uuid)", True),
    ("billing_purchase_refresh(uuid, uuid, timestamptz, text, timestamptz, timestamptz)", True),
    ("billing_sweep_due(integer)", False),
    ("billing_sweep_refresh(uuid, uuid, timestamptz, text, timestamptz, timestamptz)", False),
    ("billing_user_deleted()", False),
)

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"

# The columns every function returns about a purchase. Never the token.
_PURCHASE_COLUMNS = (
    "id uuid, sku text, kind text, valid_until timestamptz, state text, "
    "purchased_at timestamptz, checked_at timestamptz"
)
_PURCHASE_SELECT = "b.id, b.sku, b.kind, b.valid_until, b.state, b.purchased_at, b.checked_at"


def _run(statement: str) -> None:
    op.execute(statement)


def _create_tables() -> None:
    _run(
        "CREATE TABLE billing_intents ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE, "
        "sku text NOT NULL CHECK (char_length(sku) BETWEEN 1 AND 64), "
        # The SHA-256 of the random payload. The payload itself is never stored.
        "payload_hash bytea NOT NULL CHECK (octet_length(payload_hash) = 32), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "expires_at timestamptz NOT NULL DEFAULT now() + interval '15 minutes', "
        "used_at timestamptz, "
        "CONSTRAINT billing_intents_payload UNIQUE (payload_hash), "
        "CONSTRAINT billing_intents_lifetime CHECK (expires_at > created_at))"
    )
    _run("CREATE INDEX billing_intents_user ON billing_intents (user_id)")
    _run(
        "CREATE TABLE billing_purchases ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE, "
        "sku text NOT NULL CHECK (char_length(sku) BETWEEN 1 AND 64), "
        "kind text NOT NULL CHECK (kind IN ('chat', 'media')), "
        # A token belongs to one account only.
        "purchase_token text NOT NULL CHECK (char_length(purchase_token) BETWEEN 1 AND 2048), "
        "linked_token text CHECK (char_length(linked_token) BETWEEN 1 AND 2048), "
        "valid_until timestamptz, "
        "state text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'refunded', 'expired')), "
        "purchased_at timestamptz NOT NULL DEFAULT now(), "
        "checked_at timestamptz NOT NULL DEFAULT now(), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT billing_purchases_token UNIQUE (purchase_token), "
        "CONSTRAINT billing_purchases_linked_other CHECK (linked_token <> purchase_token), "
        # The chat unlock does not expire; a subscription always has an end.
        "CONSTRAINT billing_purchases_period CHECK ("
        "(kind = 'chat' AND valid_until IS NULL) OR (kind = 'media' AND valid_until IS NOT NULL)))"
    )
    _run("CREATE INDEX billing_purchases_user ON billing_purchases (user_id)")
    _run(
        "CREATE INDEX billing_purchases_linked ON billing_purchases (linked_token) "
        "WHERE linked_token IS NOT NULL"
    )
    # Every token of a subscription family (the first one, each renewal, each restored one),
    # so the account that owns the family is the only one that can bind any of them.
    _run(
        "CREATE TABLE billing_purchase_tokens ("
        "token text PRIMARY KEY CHECK (char_length(token) BETWEEN 1 AND 2048), "
        "purchase_id uuid NOT NULL REFERENCES billing_purchases (id) ON DELETE CASCADE, "
        "user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE)"
    )
    _run("CREATE INDEX billing_purchase_tokens_purchase ON billing_purchase_tokens (purchase_id)")
    _run("CREATE INDEX billing_purchase_tokens_user ON billing_purchase_tokens (user_id)")
    _run(
        "CREATE TABLE entitlement_grants ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "kind text NOT NULL CHECK (kind IN ('chat', 'media')), "
        "user_id uuid REFERENCES users (id) ON DELETE CASCADE, "
        "group_id uuid REFERENCES groups (id) ON DELETE CASCADE, "
        "reason text NOT NULL CHECK (btrim(reason) <> ''), "
        "granted_by text NOT NULL CHECK (btrim(granted_by) <> ''), "
        "valid_until timestamptz, "
        "revoked_at timestamptz, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT entitlement_grants_target CHECK (num_nonnulls(user_id, group_id) = 1))"
    )
    _run(
        "CREATE INDEX entitlement_grants_user ON entitlement_grants (user_id) "
        "WHERE user_id IS NOT NULL"
    )
    _run(
        "CREATE INDEX entitlement_grants_group ON entitlement_grants (group_id) "
        "WHERE group_id IS NOT NULL"
    )
    for table in TABLES:
        _run(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        _run(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # FORCE applies RLS to the owner too. The SECURITY DEFINER functions run as the owner,
        # and so does the server CLI: this policy is their way in. The application role has
        # neither a policy nor a grant.
        _run(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )


def _create_function(signature: str, returns: str, language: str, body: str, *extra: str) -> None:
    options = " ".join(("STABLE", *extra) if language == "sql" else extra)
    _run(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE {language} {options} {_DEFINER} AS $fn$ {body} $fn$"
    )


_ASSERT_CALLER = """
DECLARE
  v_me uuid := public.app_current_user_id();
BEGIN
  IF p_user IS NULL OR v_me IS NULL OR p_user <> v_me THEN
    RAISE EXCEPTION 'billing: not the signed-in account' USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- A writing function passes p_lock = true. The lock is held to the end of the transaction:
  -- the deletion of the account (an UPDATE of users) waits for a bind in flight, and its
  -- trigger then removes what the bind wrote. A bind that starts after the deletion committed
  -- finds no live row. A reading function (list, due) passes false: it makes the same checks
  -- without the lock, so it works in a READ ONLY transaction and blocks no one.
  IF p_lock THEN
    PERFORM 1 FROM public.users u WHERE u.id = v_me AND u.deleted_at IS NULL FOR SHARE;
  ELSE
    PERFORM 1 FROM public.users u WHERE u.id = v_me AND u.deleted_at IS NULL;
  END IF;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'billing: the account is deleted' USING ERRCODE = 'insufficient_privilege';
  END IF;
END"""

# A group grant covers the active members of the group now, so also people who join later.
_ENTITLEMENT_ACTIVE = """
  SELECT COALESCE(
    EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.deleted_at IS NULL)
    AND (
      EXISTS (SELECT 1 FROM public.billing_purchases b
        WHERE b.user_id = p_user AND b.kind = p_kind AND b.state = 'active'
          AND (b.valid_until IS NULL OR now() < b.valid_until))
      OR EXISTS (SELECT 1 FROM public.entitlement_grants g
        WHERE g.kind = p_kind AND g.revoked_at IS NULL
          AND (g.valid_until IS NULL OR now() < g.valid_until)
          AND (g.user_id = p_user OR g.group_id IN (
            SELECT m.group_id FROM public.group_people m
            WHERE m.user_id = p_user AND m.kind = 'member' AND m.left_at IS NULL)))),
    false)"""

_INTENT_CREATE = """
#variable_conflict use_column
DECLARE
  v_id uuid;
  v_expires timestamptz;
BEGIN
  PERFORM public.billing_assert_caller(p_user, true);
  -- Unused intents that expired over a day ago are of no use to anyone. Used ones stay: a
  -- restore after a reinstall sends an old payload.
  DELETE FROM public.billing_intents i
    WHERE i.user_id = p_user AND i.used_at IS NULL AND i.expires_at < now() - interval '1 day';
  INSERT INTO public.billing_intents AS i (user_id, sku, payload_hash)
    VALUES (p_user, p_sku, p_payload_hash)
    RETURNING i.id, i.expires_at INTO v_id, v_expires;
  RETURN QUERY SELECT v_id, v_expires;
END"""

# True for an intent this account issued for this sku, used or expired or not.
_INTENT_CONSUME = """
BEGIN
  PERFORM public.billing_assert_caller(p_user, true);
  UPDATE public.billing_intents i SET used_at = COALESCE(i.used_at, now())
    WHERE i.user_id = p_user AND i.sku = p_sku AND i.payload_hash = p_payload_hash;
  RETURN FOUND;
END"""

# The locks come first and in the order of the keys, so two binds that share a token never wait
# for each other in a circle. A conflict is any token or linked token of this call that is a
# token or a linked token of another account.
_PURCHASE_BIND = f"""
#variable_conflict use_column
DECLARE
  v_linked text := NULLIF(NULLIF(p_linked_token, ''), p_token);
  v_valid timestamptz := CASE WHEN p_kind = 'chat' THEN NULL ELSE p_valid_until END;
  v_key text;
  v_id uuid;
BEGIN
  PERFORM public.billing_assert_caller(p_user, true);
  -- Checked here, not by the table: the detail of a failed table check holds the whole row,
  -- and with it the token, which must reach no error message and no log.
  IF p_token IS NULL OR char_length(p_token) NOT BETWEEN 1 AND 2048
     OR char_length(v_linked) > 2048 OR p_sku IS NULL OR char_length(p_sku) NOT BETWEEN 1 AND 64
     OR p_kind IS NULL OR p_kind NOT IN ('chat', 'media')
     OR (p_kind = 'media' AND p_valid_until IS NULL) THEN
    RAISE EXCEPTION 'billing: invalid purchase' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR v_key IN
    SELECT DISTINCT k FROM unnest(ARRAY[p_token, v_linked]) AS k WHERE k IS NOT NULL ORDER BY k
  LOOP
    PERFORM pg_catalog.pg_advisory_xact_lock(
      pg_catalog.hashtextextended('billing:' || v_key, 0));
  END LOOP;
  -- Every token of a family is in billing_purchase_tokens, so a renewal token that another
  -- account stored conflicts whether it comes as the token or as the linked token. The rows
  -- are checked too, with their linked token: a row made by the server CLI or moved by the
  -- owner may have no token rows.
  IF EXISTS (SELECT 1 FROM public.billing_purchase_tokens t
      WHERE t.user_id <> p_user AND t.token IN (p_token, v_linked))
     OR EXISTS (SELECT 1 FROM public.billing_purchases b
      WHERE b.user_id <> p_user
        AND (b.purchase_token IN (p_token, v_linked) OR b.linked_token IN (p_token, v_linked)))
  THEN
    RAISE EXCEPTION 'billing_token_conflict' USING ERRCODE = 'OD409';
  END IF;
  -- A token this account already stored (the first one or a later one): idempotent. A refunded
  -- row is final and is still the row of its own tokens.
  SELECT b.id INTO v_id FROM public.billing_purchases b
    WHERE b.user_id = p_user AND (b.purchase_token = p_token OR EXISTS (
      SELECT 1 FROM public.billing_purchase_tokens t
        WHERE t.purchase_id = b.id AND t.token = p_token))
    FOR UPDATE;
  -- A renewal or a restored token of a subscription this account already has. A refunded
  -- family does not take a new token: that one is a new purchase and gets a row of its own.
  IF v_id IS NULL AND v_linked IS NOT NULL THEN
    SELECT b.id INTO v_id FROM public.billing_purchases b
      WHERE b.user_id = p_user AND b.state <> 'refunded'
        AND (b.linked_token = v_linked OR b.purchase_token = v_linked OR EXISTS (
          SELECT 1 FROM public.billing_purchase_tokens t
            WHERE t.purchase_id = b.id AND t.token = v_linked))
      ORDER BY b.valid_until DESC NULLS LAST, b.created_at, b.id LIMIT 1 FOR UPDATE;
  END IF;
  IF v_id IS NULL THEN
    BEGIN
      INSERT INTO public.billing_purchases AS b
        (user_id, sku, kind, purchase_token, linked_token, valid_until, purchased_at)
        VALUES (p_user, p_sku, p_kind, p_token, v_linked, v_valid,
          COALESCE(p_purchased_at, now()))
        RETURNING b.id INTO v_id;
    EXCEPTION WHEN unique_violation THEN
      -- Unreachable under the locks; its detail would name the token.
      RAISE EXCEPTION 'billing_token_conflict' USING ERRCODE = 'OD409';
    END;
  ELSE
    -- Only forward: the period grows, a refund stays a refund, an expired row whose period
    -- now reaches into the future is active again. The token of the row does not change. The
    -- linked token is learned once, and only from a token this row has not seen: a row made
    -- from its first token keeps linked_token NULL, whatever renewal token a later call links to
    -- (billing_purchase_due answers COALESCE(linked_token, purchase_token)).
    UPDATE public.billing_purchases b SET
      valid_until = CASE WHEN b.kind = 'chat' THEN NULL
        ELSE GREATEST(b.valid_until, v_valid) END,
      linked_token = CASE WHEN b.linked_token IS NULL AND v_linked IS DISTINCT FROM b.purchase_token
          AND NOT EXISTS (SELECT 1 FROM public.billing_purchase_tokens t
            WHERE t.purchase_id = b.id AND t.token = v_linked)
        THEN v_linked ELSE b.linked_token END,
      state = CASE WHEN b.state = 'expired' AND b.kind = 'media' AND v_valid > now()
        THEN 'active' ELSE b.state END,
      checked_at = now()
      WHERE b.id = v_id;
  END IF;
  -- Remember every token of this call, and the first token of the row. A token that is stored
  -- already is kept as it is (it is this account's: the conflict check ran under the locks).
  INSERT INTO public.billing_purchase_tokens (token, purchase_id, user_id)
    SELECT k, v_id, p_user FROM unnest(ARRAY[p_token, v_linked, (
      SELECT x.purchase_token FROM public.billing_purchases x WHERE x.id = v_id)]) AS k
    WHERE k IS NOT NULL
    ON CONFLICT (token) DO NOTHING;
  RETURN QUERY SELECT {_PURCHASE_SELECT} FROM public.billing_purchases b WHERE b.id = v_id;
END"""

_PURCHASE_LIST = f"""
BEGIN
  PERFORM public.billing_assert_caller(p_user, false);
  RETURN QUERY SELECT {_PURCHASE_SELECT} FROM public.billing_purchases b
    WHERE b.user_id = p_user ORDER BY b.created_at, b.id;
END"""

# The due rules, once. A subscription (``media``) is due when its period has ended or ends within
# a day (an expired one too: a renewal may have happened), or when it was not asked about for
# seven days (else the refund of a subscription far from its end would be noticed on its last
# day); in every case only if it was last checked more than an hour ago, so a row that Bazaar
# keeps refusing cannot hold the first places on every refresh. A subscription that ended more
# than seven days ago is dead and is not asked about again (a restore binds it anew). A one-time
# purchase (``chat``) is due once a day for the first 30 days after it was bought (the refund
# window that matters) and then once every 30 days: a bounded check, never continuous polling.
# A refund is final and is never asked about again. Used by ``billing_purchase_due`` (the
# app's refresh) and ``billing_sweep_due`` (the owner's sweep), so the two always agree.
_PURCHASE_IS_DUE = """
  SELECT p_state <> 'refunded' AND (
    (p_kind = 'media' AND p_valid_until IS NOT NULL
      AND p_valid_until > now() - interval '7 days'
      AND (p_checked_at IS NULL OR p_checked_at < now() - interval '1 hour')
      AND (p_valid_until <= now() + interval '1 day'
           OR p_checked_at IS NULL OR p_checked_at < now() - interval '7 days'))
    OR (p_kind = 'chat' AND p_state = 'active'
      AND p_checked_at < now() - CASE
        WHEN COALESCE(p_purchased_at, now()) > now() - interval '30 days' THEN interval '24 hours'
        ELSE interval '30 days' END))"""

# The only function the application may call that returns a token. The oldest check comes
# first, so every row gets its turn. The token returned is the first token of the subscription:
# the linked token when the row was created from a renewal or restored token (a restore on a new
# account), else the token of the row. The Bazaar status API answers for that one only.
_PURCHASE_DUE = """
BEGIN
  PERFORM public.billing_assert_caller(p_user, false);
  RETURN QUERY SELECT b.id, b.sku, b.kind, COALESCE(b.linked_token, b.purchase_token),
      b.linked_token, b.checked_at
    FROM public.billing_purchases b
    WHERE b.user_id = p_user
      AND public.billing_purchase_is_due(b.kind, b.state, b.valid_until, b.checked_at,
        b.purchased_at)
    ORDER BY b.checked_at NULLS FIRST, b.created_at, b.id;
END"""

# The refresh rules, once, for the application (billing_purchase_refresh) and the owner's sweep
# (billing_sweep_refresh). No caller check: only those two call it, and neither the application
# nor PUBLIC may execute it. NULL leaves a value as it is. A refund is final. A chat purchase has
# no period. A subscription's end is exactly what Bazaar answered last (it can shorten; when
# Bazaar fails nothing is written, so it never extends past the last answer). The state
# ``active`` is written only while that end is in the future; otherwise the state stays as it
# is. The time of the check never lies in the future, so a wrong clock cannot switch the
# re-check off. ``p_seen_checked_at`` is the ``checked_at`` the caller read when it picked the
# row (from ``billing_purchase_due`` or ``billing_sweep_due``): when the stored value differs, a
# newer bind or refresh happened while Bazaar was being asked, the answer is stale and nothing is
# written (no row is returned). NULL turns the guard off. A refund is the exception: it is final
# and true whenever it was read, so it is written anyway.
_REFRESH_APPLY = f"""
BEGIN
  IF p_state IS NOT NULL AND p_state NOT IN ('active', 'refunded', 'expired') THEN
    RAISE EXCEPTION 'billing: invalid state' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  RETURN QUERY WITH u AS (
    UPDATE public.billing_purchases b SET
      valid_until = CASE WHEN b.kind = 'chat' THEN NULL
        ELSE COALESCE(p_valid_until, b.valid_until) END,
      state = CASE
        WHEN b.state = 'refunded' THEN b.state
        WHEN p_state = 'active' AND b.kind = 'media'
          AND COALESCE(p_valid_until, b.valid_until) <= now() THEN b.state
        ELSE COALESCE(p_state, b.state) END,
      checked_at = LEAST(COALESCE(p_checked_at, now()), now())
      WHERE b.id = p_id AND b.user_id = p_user
        AND (p_seen_checked_at IS NULL OR b.checked_at = p_seen_checked_at
             OR p_state = 'refunded')
      RETURNING {_PURCHASE_SELECT})
    SELECT u.id, u.sku, u.kind, u.valid_until, u.state, u.purchased_at, u.checked_at FROM u;
END"""

_PURCHASE_REFRESH = """
BEGIN
  PERFORM public.billing_assert_caller(p_user, true);
  RETURN QUERY SELECT a.id, a.sku, a.kind, a.valid_until, a.state, a.purchased_at, a.checked_at
    FROM public.billing_refresh_apply(p_user, p_id, p_valid_until, p_state, p_checked_at,
      p_seen_checked_at) a;
END"""

# Owner only (no caller check: there is no signed-in account). The rows of every account that
# are due, at most p_limit, the oldest check first, with the first token. Only the sweep command
# calls it, as opendong_owner; the application role cannot execute it.
_SWEEP_DUE = """
#variable_conflict use_column
BEGIN
  IF p_limit IS NULL OR p_limit < 1 THEN
    RAISE EXCEPTION 'billing: invalid limit' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  RETURN QUERY SELECT b.id, b.user_id, b.sku, b.kind, COALESCE(b.linked_token, b.purchase_token),
      now() - b.purchased_at, b.checked_at
    FROM public.billing_purchases b
    WHERE public.billing_purchase_is_due(b.kind, b.state, b.valid_until, b.checked_at,
      b.purchased_at)
    ORDER BY b.checked_at NULLS FIRST, b.created_at, b.id
    LIMIT p_limit;
END"""

# Owner only. Writes one answer of Bazaar (or only moves the check time) by the rules above.
_SWEEP_REFRESH = """
BEGIN
  RETURN QUERY SELECT a.id, a.sku, a.kind, a.valid_until, a.state, a.purchased_at, a.checked_at
    FROM public.billing_refresh_apply(p_user, p_id, p_valid_until, p_state, p_checked_at,
      p_seen_checked_at) a;
END"""

# The personal data is erased with the account, so the person can bind the token again.
_USER_DELETED = """
BEGIN
  DELETE FROM public.billing_purchase_tokens WHERE user_id = NEW.id;
  DELETE FROM public.billing_purchases WHERE user_id = NEW.id;
  DELETE FROM public.billing_intents WHERE user_id = NEW.id;
  DELETE FROM public.entitlement_grants WHERE user_id = NEW.id;
  RETURN NULL;
END"""


def _create_functions() -> None:
    _create_function(
        "billing_assert_caller(p_user uuid, p_lock boolean)", "void", "plpgsql", _ASSERT_CALLER
    )
    _create_function(
        "billing_purchase_is_due(p_kind text, p_state text, p_valid_until timestamptz, "
        "p_checked_at timestamptz, p_purchased_at timestamptz)",
        "boolean",
        "sql",
        _PURCHASE_IS_DUE,
    )
    _create_function(
        "billing_refresh_apply(p_user uuid, p_id uuid, p_valid_until timestamptz, "
        "p_state text, p_checked_at timestamptz, p_seen_checked_at timestamptz DEFAULT NULL)",
        f"TABLE ({_PURCHASE_COLUMNS})",
        "plpgsql",
        _REFRESH_APPLY,
    )
    _create_function(
        "entitlement_active(p_user uuid, p_kind text)", "boolean", "sql", _ENTITLEMENT_ACTIVE
    )
    _create_function(
        "billing_intent_create(p_user uuid, p_sku text, p_payload_hash bytea)",
        "TABLE (id uuid, expires_at timestamptz)",
        "plpgsql",
        _INTENT_CREATE,
    )
    _create_function(
        "billing_intent_consume(p_user uuid, p_sku text, p_payload_hash bytea)",
        "boolean",
        "plpgsql",
        _INTENT_CONSUME,
    )
    _create_function(
        "billing_purchase_bind(p_user uuid, p_sku text, p_kind text, p_token text, "
        "p_linked_token text, p_valid_until timestamptz, p_purchased_at timestamptz)",
        f"TABLE ({_PURCHASE_COLUMNS})",
        "plpgsql",
        _PURCHASE_BIND,
    )
    _create_function(
        "billing_purchase_list(p_user uuid)",
        f"TABLE ({_PURCHASE_COLUMNS})",
        "plpgsql",
        _PURCHASE_LIST,
        "STABLE",
    )
    _create_function(
        "billing_purchase_due(p_user uuid)",
        "TABLE (id uuid, sku text, kind text, token text, linked_token text, "
        "checked_at timestamptz)",
        "plpgsql",
        _PURCHASE_DUE,
        "STABLE",
    )
    _create_function(
        "billing_purchase_refresh(p_user uuid, p_id uuid, p_valid_until timestamptz, "
        "p_state text, p_checked_at timestamptz, p_seen_checked_at timestamptz DEFAULT NULL)",
        f"TABLE ({_PURCHASE_COLUMNS})",
        "plpgsql",
        _PURCHASE_REFRESH,
    )
    _create_function(
        "billing_sweep_due(p_limit integer)",
        "TABLE (id uuid, user_id uuid, sku text, kind text, token text, purchase_age interval, "
        "checked_at timestamptz)",
        "plpgsql",
        _SWEEP_DUE,
        "STABLE",
    )
    _create_function(
        "billing_sweep_refresh(p_user uuid, p_id uuid, p_valid_until timestamptz, "
        "p_state text, p_checked_at timestamptz, p_seen_checked_at timestamptz DEFAULT NULL)",
        f"TABLE ({_PURCHASE_COLUMNS})",
        "plpgsql",
        _SWEEP_REFRESH,
    )
    _create_function("billing_user_deleted()", "trigger", "plpgsql", _USER_DELETED)
    _run(
        "CREATE TRIGGER users_billing_deleted AFTER UPDATE OF deleted_at ON public.users "
        "FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL) "
        "EXECUTE FUNCTION public.billing_user_deleted()"
    )


def upgrade() -> None:
    _create_tables()
    _create_functions()
    # A trigger fires without EXECUTE. Postgres grants EXECUTE on a new function to PUBLIC, so
    # every function is revoked from it; the ones the application may not call (the helpers, the
    # rules function and the sweep functions, which return the tokens of every account) are
    # revoked from opendong_app by name too and kept for opendong_owner alone.
    for signature, for_app in FUNCTIONS:
        _run(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            _run(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
        else:
            _run(f"REVOKE ALL ON FUNCTION public.{signature} FROM opendong_app")
            _run(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_owner")


_REFUSE_WITH_PURCHASES = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.billing_purchases) THEN
    RAISE EXCEPTION 'cannot downgrade 0019_billing: billing_purchases is not empty. '
      'The purchases would be lost. Nothing was changed.';
  END IF;
  IF EXISTS (SELECT 1 FROM public.entitlement_grants g
      WHERE g.revoked_at IS NULL AND (g.valid_until IS NULL OR g.valid_until > now())) THEN
    RAISE EXCEPTION 'cannot downgrade 0019_billing: entitlement_grants has a grant that is '
      'neither revoked nor expired. The free entitlements would be lost. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # No purchase or grant may appear between the check and the end of the transaction.
    _run("LOCK TABLE billing_purchases, entitlement_grants IN ACCESS EXCLUSIVE MODE")
    _run(_REFUSE_WITH_PURCHASES)
    _run("DROP TRIGGER users_billing_deleted ON public.users")
    # With the tables go their keys, policies and indexes.
    _run("DROP TABLE " + ", ".join(f"public.{table}" for table in TABLES))
    for signature, _ in reversed(FUNCTIONS):
        _run(f"DROP FUNCTION public.{signature}")
