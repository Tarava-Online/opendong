"""Gift codes: a code gives a group chat and a limited number of photos for a limited time.

Design: docs/adr/0011-paid-modules-bazaar.md ("Gift codes"). Run as ``opendong_owner``.

- ``gift_codes`` and ``gift_redemptions``: forced RLS, one policy for the owner, no policy and no
  privilege for the application role. The operator command writes the codes as the owner. A code
  is public by design and stored folded and readable; the limits are the lock.
- ``entitlement_grants`` gets ``max_photos`` and ``max_bytes`` (both or neither, only for a media
  grant of a group). A grant without them is unlimited, as before.
- ``event_files.gift_grant_id``: the limited grant that a stored photo counts against. The key has
  no ON DELETE action: a stored file never changes (``event_files_guard``), and a grant that files
  name is revoked, never deleted.
- ``gift_redeem(code)`` is the only way to use a code. The caller comes from the session. It locks
  the group row, then the code row, and judges everything in later statements, so concurrent calls
  can pass neither the number of groups nor the two unique rules. It writes nothing unless it
  answers ``created``; every other answer is one word that the service maps to an API error.
- ``gift_state()``: what an active member of the session's group may know. Never the code, the
  account that used it or an id.
- ``media_unlimited`` and ``media_gift_grant`` split the rule of ``entitlement_active_in`` for
  media into its two halves; ``media_gift_room()`` answers for the caller of the session.
- ``entitlement_active`` (what the billing views tell an account it holds; no lock uses it) no
  longer counts the grants of a gift: a gift of the group must not look like a purchase, or a
  member could not buy while it runs. ``gift_state`` tells about the gift.
- ``chat_unlock_store``: a stored chat unlock that comes from a gift gives way to a purchase or
  another grant of the organizer, so the end of the gift does not end what they paid for.
- ``event_file_add`` is the body of 0023 with one more judgement after the money: without an
  unlimited right, only photos, only within both limits of the gift.

A redemption outlives its group and its account (``ON DELETE SET NULL``): it still counts as used.

The downgrade refuses, and changes nothing, while a limited grant is in force or a file names one.
The codes and their redemptions are dropped, so a code made again after a new upgrade can be used
again by the same groups. ``event_file_add`` is again exactly that of 0023, ``entitlement_active``
that of 0019 and ``chat_unlock_store`` that of 0020.

Revision ID: 0024_gift_codes
Revises: 0023_event_files
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0024_gift_codes"
down_revision = "0023_event_files"
branch_labels = None
depends_on = None

TABLES = ("gift_codes", "gift_redemptions")
# (signature, executable by the application), in the order of creation.
FUNCTIONS = (
    ("media_unlimited(uuid, uuid)", False),
    ("media_gift_grant(uuid, uuid)", False),
    ("media_gift_room()", True),
    ("gift_state()", True),
    ("gift_redeem(text)", True),
)

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"

# Unchanged since 0023; app/events/files.py has the same for its checks before the body.
_MAX_FILES_PER_EVENT = 500
_MAX_EVENT_BYTES = 200 * 1024 * 1024
_MAX_GROUP_BYTES = 1024 * 1024 * 1024
_SERVER_LOCK = "18, 1"


def _refuse(message: str, name: str) -> str:
    """A named check violation; app/errors.py maps the name to an API error."""
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = 'check_violation', CONSTRAINT = '{name}';"


_NOT_FOUND = _refuse("not found", "opendong_file_not_found")
_READ_COMMITTED = """  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;"""


def _create_tables() -> None:
    op.execute(
        "CREATE TABLE gift_codes ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        # Folded by app/billing/gifts.py.
        "code text NOT NULL CHECK (char_length(code) BETWEEN 4 AND 32), "
        "valid_days integer NOT NULL CHECK (valid_days BETWEEN 1 AND 366), "
        "max_groups integer NOT NULL CHECK (max_groups > 0), "
        "max_photos integer NOT NULL CHECK (max_photos > 0), "
        "max_bytes bigint NOT NULL CHECK (max_bytes > 0), "
        "redeem_until timestamptz NOT NULL, "
        "stopped_at timestamptz, "
        "created_by text NOT NULL CHECK (btrim(created_by) <> ''), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT gift_codes_code UNIQUE (code))"
    )
    op.execute(
        "CREATE TABLE gift_redemptions ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "code_id uuid NOT NULL REFERENCES gift_codes (id), "
        "group_id uuid REFERENCES groups (id) ON DELETE SET NULL, "
        "user_id uuid REFERENCES users (id) ON DELETE SET NULL, "
        "chat_grant_id uuid REFERENCES entitlement_grants (id) ON DELETE SET NULL, "
        "media_grant_id uuid REFERENCES entitlement_grants (id) ON DELETE SET NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT gift_redemptions_group UNIQUE (code_id, group_id), "
        "CONSTRAINT gift_redemptions_user UNIQUE (code_id, user_id))"
    )
    for column in ("group_id", "user_id", "chat_grant_id", "media_grant_id"):
        op.execute(f"CREATE INDEX gift_redemptions_{column} ON gift_redemptions ({column})")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )


def _add_columns() -> None:
    op.execute(
        "ALTER TABLE entitlement_grants ADD COLUMN max_photos integer, "
        "ADD COLUMN max_bytes bigint, "
        "ADD CONSTRAINT entitlement_grants_limits CHECK ("
        "num_nonnulls(max_photos, max_bytes) = 0 OR (num_nonnulls(max_photos, max_bytes) = 2 "
        "AND kind = 'media' AND group_id IS NOT NULL AND max_photos > 0 AND max_bytes > 0))"
    )
    op.execute(
        "ALTER TABLE event_files ADD COLUMN gift_grant_id uuid, "
        "ADD CONSTRAINT event_files_gift_grant FOREIGN KEY (gift_grant_id) "
        "REFERENCES entitlement_grants (id)"
    )
    op.execute(
        "CREATE INDEX event_files_gift_grant_index ON event_files (gift_grant_id) "
        "WHERE gift_grant_id IS NOT NULL"
    )


_IS_MEMBER = (
    "EXISTS (SELECT 1 FROM public.group_people m JOIN public.users u ON u.id = m.user_id "
    "WHERE m.group_id = p_group AND m.user_id = p_user AND m.kind = 'member' "
    "AND m.left_at IS NULL AND u.deleted_at IS NULL)"
)
_IN_FORCE = "g.revoked_at IS NULL AND (g.valid_until IS NULL OR now() < g.valid_until)"

# A media right with no limit that counts in p_group: entitlement_active_in of 0020 for media,
# without the limited grants.
_MEDIA_UNLIMITED = f"""
  SELECT COALESCE(
    EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.deleted_at IS NULL)
    AND (
      EXISTS (SELECT 1 FROM public.billing_purchases b
        WHERE b.user_id = p_user AND b.kind = 'media' AND b.state = 'active'
          AND (b.valid_until IS NULL OR now() < b.valid_until))
      OR EXISTS (SELECT 1 FROM public.entitlement_grants g
        WHERE g.kind = 'media' AND g.max_photos IS NULL AND {_IN_FORCE}
          AND (g.user_id = p_user OR (g.group_id = p_group AND {_IS_MEMBER})))),
    false)"""

# The limited grant of p_group in force, for an active member of it.
_MEDIA_GIFT_GRANT = f"""
  SELECT g.id FROM public.entitlement_grants g
  WHERE g.group_id = p_group AND g.kind = 'media' AND g.max_photos IS NOT NULL
    AND {_IN_FORCE} AND {_IS_MEMBER}
  ORDER BY g.created_at DESC, g.id LIMIT 1"""

# For the caller of the session, whose settings are NULL when empty or unset. One row always.
# With enforcement off, or with an unlimited right, the gift plays no part.
_MEDIA_GIFT_ROOM = """
  SELECT x.grant_id IS NOT NULL, COALESCE((
    SELECT count(f.id) >= g.max_photos OR COALESCE(sum(f.byte_size), 0) >= g.max_bytes
    FROM public.entitlement_grants g LEFT JOIN public.event_files f ON f.gift_grant_id = g.id
    WHERE g.id = x.grant_id GROUP BY g.id), false)
  FROM (SELECT CASE
    WHEN public.billing_enforced() AND NOT public.media_unlimited(
      public.app_current_user_id(), public.app_current_group_id())
    THEN public.media_gift_grant(public.app_current_user_id(), public.app_current_group_id())
  END AS grant_id) x"""

# No row for who is not an active member of the session's group. The gift is the newest one that
# was not revoked, also after its end; its columns are NULL when there is none.
_GIFT_STATE = f"""
  SELECT
    public.billing_enforced()
      AND EXISTS (SELECT 1 FROM public.gift_codes c
        WHERE c.stopped_at IS NULL AND now() < c.redeem_until
          AND (SELECT count(*) FROM public.gift_redemptions r WHERE r.code_id = c.id)
            < c.max_groups)
      AND NOT EXISTS (SELECT 1 FROM public.entitlement_grants g
        WHERE g.group_id = me.group_id AND g.max_photos IS NOT NULL AND {_IN_FORCE}),
    now() < gift.valid_until, gift.valid_until, gift.max_photos,
    COALESCE(used.photos, 0), gift.max_bytes, COALESCE(used.bytes, 0)::bigint
  FROM (SELECT public.app_current_group_id() AS group_id
    WHERE public.app_current_person_id() IS NOT NULL) me
  LEFT JOIN LATERAL (
    SELECT g.id, g.valid_until, g.max_photos, g.max_bytes
    FROM public.gift_redemptions r JOIN public.entitlement_grants g ON g.id = r.media_grant_id
    WHERE r.group_id = me.group_id AND g.revoked_at IS NULL
    ORDER BY r.created_at DESC, r.id LIMIT 1) gift ON true
  LEFT JOIN LATERAL (
    SELECT count(*) AS photos, sum(f.byte_size) AS bytes
    FROM public.event_files f WHERE f.gift_grant_id = gift.id) used ON true"""

# The order of the answers is that of the contract. An unknown, a stopped and an expired code are
# one answer. Who is not an active member locks nothing. The lock on the code row serialises all
# uses of one code, the lock on the group row all gifts of one group; the order is always the
# group, then the code.
_GIFT_REDEEM = f"""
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
  IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = v_user
      AND u.deleted_at IS NULL AND u.email IS NOT NULL AND u.email_verified_at IS NOT NULL) THEN
    RETURN 'email_not_verified';
  END IF;
  -- A gift means nothing while the switch is off, so it must not use up a place.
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
  -- An address may belong to several accounts. Only one of them uses the code.
  IF EXISTS (SELECT 1 FROM public.gift_redemptions r JOIN public.users o ON o.id = r.user_id
      JOIN public.users me ON me.id = v_user AND lower(me.email) = lower(o.email)
      WHERE r.code_id = v_code.id AND o.email_verified_at IS NOT NULL) THEN
    RETURN 'account_used';
  END IF;
  IF EXISTS (SELECT 1 FROM public.gift_redemptions r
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


def _create_functions() -> None:
    for signature, returns, language, body in (
        ("media_unlimited(p_user uuid, p_group uuid)", "boolean", "sql STABLE", _MEDIA_UNLIMITED),
        ("media_gift_grant(p_user uuid, p_group uuid)", "uuid", "sql STABLE", _MEDIA_GIFT_GRANT),
        (
            "media_gift_room()",
            "TABLE (gift_only boolean, gift_full boolean)",
            "sql STABLE",
            _MEDIA_GIFT_ROOM,
        ),
        (
            "gift_state()",
            "TABLE (can_redeem boolean, active boolean, valid_until timestamptz, "
            "photos_max integer, photos_used bigint, bytes_max bigint, bytes_used bigint)",
            "sql STABLE",
            _GIFT_STATE,
        ),
        ("gift_redeem(p_code text)", "text", "plpgsql", _GIFT_REDEEM),
    ):
        op.execute(
            f"CREATE FUNCTION public.{signature} RETURNS {returns} "
            f"LANGUAGE {language} {_DEFINER} AS $fn${body}$fn$"
        )
    for signature, for_app in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")


# ---------------------------------------------------------------- entitlement_active
_NOT_A_GIFT = """
          AND NOT EXISTS (SELECT 1 FROM public.gift_redemptions r
            WHERE r.chat_grant_id = g.id OR r.media_grant_id = g.id)"""


def _replace_entitlement_active(check: str = "") -> None:
    """The body of 0019. Without arguments it is exactly that one. CREATE OR REPLACE keeps the
    owner and the grants."""
    op.execute(
        "CREATE OR REPLACE FUNCTION public.entitlement_active(p_user uuid, p_kind text) "
        f"RETURNS boolean LANGUAGE sql STABLE {_DEFINER} AS $fn$ "
        f"""
  SELECT COALESCE(
    EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.deleted_at IS NULL)
    AND (
      EXISTS (SELECT 1 FROM public.billing_purchases b
        WHERE b.user_id = p_user AND b.kind = p_kind AND b.state = 'active'
          AND (b.valid_until IS NULL OR now() < b.valid_until))
      OR EXISTS (SELECT 1 FROM public.entitlement_grants g
        WHERE g.kind = p_kind AND g.revoked_at IS NULL
          AND (g.valid_until IS NULL OR now() < g.valid_until){check}
          AND (g.user_id = p_user OR g.group_id IN (
            SELECT m.group_id FROM public.group_people m
            WHERE m.user_id = p_user AND m.kind = 'member' AND m.left_at IS NULL)))),
    false)"""
        " $fn$"
    )


# ---------------------------------------------------------------- chat_unlock_store
_UNLOCK_NOT_FROM_GIFT = """ AND NOT EXISTS (
      SELECT 1 FROM public.event_chat_unlocks c
      JOIN public.gift_redemptions r ON r.chat_grant_id = c.grant_id
      WHERE c.event_id = p_event)"""
_GIFTS_LAST = "(EXISTS (SELECT 1 FROM public.gift_redemptions r WHERE r.chat_grant_id = g.id)), "
# Here the stored unlock is invalid, or it comes from a gift. The second stays unless p_user holds
# something better than a gift.
_KEEP_GIFT_UNLOCK = """  IF v_purchase IS NULL AND public.chat_unlock_valid(p_event) IS NOT NULL
      AND (v_grant IS NULL OR EXISTS (
        SELECT 1 FROM public.gift_redemptions r WHERE r.chat_grant_id = v_grant)) THEN
    RETURN true;
  END IF;
"""


def _replace_unlock_store(not_from_gift: str = "", gifts_last: str = "", keep: str = "") -> None:
    """The body of 0020. Without arguments it is exactly that one. CREATE OR REPLACE keeps the
    owner and the grants."""
    op.execute(
        "CREATE OR REPLACE FUNCTION public.chat_unlock_store(p_event uuid, p_user uuid) "
        f"RETURNS boolean LANGUAGE plpgsql VOLATILE {_DEFINER} AS $fn$"
        f"""
#variable_conflict use_column
DECLARE
  v_group uuid;
  v_purchase uuid;
  v_grant uuid;
BEGIN
  IF NOT public.billing_enforced() THEN
    RETURN true;
  END IF;
  SELECT e.group_id INTO v_group FROM public.events e WHERE e.id = p_event;
  IF v_group IS NULL OR p_user IS NULL THEN
    RETURN false;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.deleted_at IS NULL) THEN
    RETURN false;
  END IF;
  IF public.chat_unlock_valid(p_event) IS NOT NULL{not_from_gift} THEN
    RETURN true;
  END IF;
  SELECT b.id INTO v_purchase FROM public.billing_purchases b
    WHERE b.user_id = p_user AND b.kind = 'chat' AND b.state = 'active'
      AND (b.valid_until IS NULL OR now() < b.valid_until)
    ORDER BY b.created_at, b.id LIMIT 1;
  IF v_purchase IS NULL THEN
    SELECT g.id INTO v_grant FROM public.entitlement_grants g
      WHERE g.kind = 'chat' AND g.revoked_at IS NULL
        AND (g.valid_until IS NULL OR now() < g.valid_until)
        AND (g.user_id = p_user
          OR (g.group_id = v_group AND EXISTS (SELECT 1 FROM public.group_people m
            WHERE m.group_id = g.group_id AND m.user_id = p_user AND m.kind = 'member'
              AND m.left_at IS NULL)))
      ORDER BY {gifts_last}(g.user_id IS NULL), g.created_at, g.id LIMIT 1;
  END IF;
{keep}  IF v_purchase IS NULL AND v_grant IS NULL THEN
    RETURN false;
  END IF;
  -- Only an invalid row can be here (checked above): replace it. A concurrent writer that wins
  -- the insert leaves a row that is just as good.
  BEGIN
    DELETE FROM public.event_chat_unlocks c WHERE c.event_id = p_event;
    INSERT INTO public.event_chat_unlocks (event_id, unlocked_by, purchase_id, grant_id)
      VALUES (p_event, p_user, v_purchase, v_grant)
      ON CONFLICT (event_id) DO NOTHING;
  EXCEPTION WHEN foreign_key_violation THEN
    -- The purchase or the grant went with the deletion of its account while this ran.
    RETURN false;
  END;
  RETURN public.chat_unlock_valid(p_event) IS NOT NULL;
END"""
        "$fn$"
    )


# ---------------------------------------------------------------- event_file_add
def _replace_event_file_add(
    declare: str = "", check: str = "", column: str = "", value: str = ""
) -> None:
    """The body of 0023. Without arguments it is exactly that one. CREATE OR REPLACE keeps the
    owner and the grants."""
    op.execute(
        "CREATE OR REPLACE FUNCTION public.event_file_add(p_id uuid, p_event_id uuid, "
        "p_upload_id uuid, p_upload_sha256 bytea, p_kind text, p_content_type text, p_name text, "
        "p_byte_size integer, p_object_key text, p_preview bytea, p_server_quota bigint) "
        f"RETURNS uuid LANGUAGE plpgsql {_DEFINER} AS $$ "
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_status text;
  v_reason text;
  v_id uuid;
  v_hash bytea;
  v_count bigint;
  v_event_bytes bigint;
  v_group_bytes bigint;
  v_server_bytes bigint;
{declare}BEGIN
{_READ_COMMITTED}
  IF public.app_current_person_id() IS NULL THEN
    {_NOT_FOUND}
  END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  PERFORM 1 FROM public.events e WHERE e.group_id = v_group AND e.id = p_event_id FOR SHARE;
  v_me := public.app_current_person_id();
  IF v_me IS NULL OR NOT public.app_can_see_event(p_event_id) THEN
    {_NOT_FOUND}
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.event_attendees a
      WHERE a.group_id = v_group AND a.event_id = p_event_id AND a.person_id = v_me) THEN
    {_refuse("only an attendee uploads", "opendong_file_not_attendee")}
  END IF;
  SELECT f.id, f.upload_sha256 INTO v_id, v_hash FROM public.event_files f
    WHERE f.event_id = p_event_id AND f.uploaded_by_person_id = v_me
    AND f.upload_id = p_upload_id;
  IF FOUND THEN
    IF v_hash IS DISTINCT FROM p_upload_sha256 THEN
      {_refuse("the upload id has other content", "opendong_file_upload_id")}
    END IF;
    RETURN v_id;
  END IF;
  SELECT e.status INTO v_status FROM public.events e
    WHERE e.group_id = v_group AND e.id = p_event_id;
  IF v_status IS NULL OR v_status NOT IN ('scheduled', 'finalized', 'settled') THEN
    {_refuse("the event takes no files", "opendong_file_not_editable")}
  END IF;
  -- Money (ADR-0011), judged again here: the check before the body is skipped for a replay,
  -- and the replayed file may have been deleted while the body was received.
  v_reason := public.media_upload_reason(p_event_id);
  IF v_reason = 'locked' THEN
    {_NOT_FOUND}
  ELSIF v_reason = 'not_paid' THEN
    {_refuse("media is not paid", "opendong_file_media_not_paid")}
  END IF;
{check}  -- No other upload of the group can change these while the group row is held.
  SELECT count(*), COALESCE(sum(f.byte_size), 0) INTO v_count, v_event_bytes
    FROM public.event_files f WHERE f.event_id = p_event_id;
  IF v_count >= {_MAX_FILES_PER_EVENT} THEN
    {_refuse("too many files", "opendong_file_limit")}
  END IF;
  IF v_event_bytes + p_byte_size > {_MAX_EVENT_BYTES} THEN
    {_refuse("the event is full", "opendong_file_event_full")}
  END IF;
  SELECT COALESCE(sum(f.byte_size), 0) INTO v_group_bytes
    FROM public.event_files f WHERE f.group_id = v_group;
  IF v_group_bytes + p_byte_size > {_MAX_GROUP_BYTES} THEN
    {_refuse("the group is full", "opendong_file_group_full")}
  END IF;
  -- Always the last lock. The sum is a later statement, so it sees every committed upload.
  PERFORM pg_catalog.pg_advisory_xact_lock({_SERVER_LOCK});
  SELECT COALESCE(sum(f.byte_size), 0) INTO v_server_bytes FROM public.event_files f;
  IF p_server_quota IS NULL OR v_server_bytes + p_byte_size > p_server_quota THEN
    {_refuse("the server is full", "opendong_file_server_full")}
  END IF;
  INSERT INTO public.event_files (id, group_id, event_id, uploaded_by_person_id, upload_id,
      upload_sha256, kind, content_type, name, byte_size, object_key, preview{column})
    VALUES (p_id, v_group, p_event_id, v_me, p_upload_id, p_upload_sha256, p_kind,
      p_content_type, p_name, p_byte_size, p_object_key, p_preview{value});
  RETURN p_id;
END"""
        " $$"
    )


_GIFT_DECLARE = """  v_gift uuid;
  v_gift_files bigint;
  v_gift_bytes bigint;
  v_gift_max_files bigint;
  v_gift_max_bytes bigint;
"""
# media_upload_reason found a right a moment ago. If it is gone now (a revocation in between),
# neither half of the rule finds it and the upload is not paid.
_GIFT_CHECK = f"""  IF public.billing_enforced()
      AND NOT public.media_unlimited(public.app_current_user_id(), v_group) THEN
    v_gift := public.media_gift_grant(public.app_current_user_id(), v_group);
    IF v_gift IS NULL THEN
      {_refuse("media is not paid", "opendong_file_media_not_paid")}
    END IF;
    IF p_kind <> 'photo' THEN
      {_refuse("the gift is for photos", "opendong_file_gift_photos_only")}
    END IF;
    SELECT g.max_photos, g.max_bytes INTO v_gift_max_files, v_gift_max_bytes
      FROM public.entitlement_grants g WHERE g.id = v_gift;
    SELECT count(*), COALESCE(sum(f.byte_size), 0) INTO v_gift_files, v_gift_bytes
      FROM public.event_files f WHERE f.gift_grant_id = v_gift;
    IF v_gift_files >= v_gift_max_files OR v_gift_bytes + p_byte_size > v_gift_max_bytes THEN
      {_refuse("the gift is full", "opendong_file_gift_full")}
    END IF;
  END IF;
"""


def upgrade() -> None:
    # Both tables at once, in the order an upload reads them, and never a long queue behind a
    # migration that waits: it fails after five seconds, changes nothing and can be run again.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE event_files, entitlement_grants IN ACCESS EXCLUSIVE MODE")
    _create_tables()
    _add_columns()
    _create_functions()
    _replace_entitlement_active(_NOT_A_GIFT)
    _replace_unlock_store(_UNLOCK_NOT_FROM_GIFT, _GIFTS_LAST, _KEEP_GIFT_UNLOCK)
    _replace_event_file_add(_GIFT_DECLARE, _GIFT_CHECK, ", gift_grant_id", ", v_gift")


_REFUSE_WITH_GIFTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.entitlement_grants g WHERE g.max_photos IS NOT NULL
      AND g.revoked_at IS NULL AND (g.valid_until IS NULL OR now() < g.valid_until)) THEN
    RAISE EXCEPTION 'cannot downgrade 0024_gift_codes: a gift is in force and would lose its '
      'limits. Nothing was changed.';
  END IF;
  IF EXISTS (SELECT 1 FROM public.event_files f WHERE f.gift_grant_id IS NOT NULL) THEN
    RAISE EXCEPTION 'cannot downgrade 0024_gift_codes: a file belongs to a gift. '
      'Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # No gift and no file may appear between the check and the end of the transaction.
    op.execute("LOCK TABLE gift_codes, entitlement_grants, event_files IN ACCESS EXCLUSIVE MODE")
    op.execute(_REFUSE_WITH_GIFTS)
    _replace_event_file_add()
    _replace_entitlement_active()
    _replace_unlock_store()
    for signature, _ in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION public.{signature}")
    # With the columns go their index and constraints, with the tables their policies.
    op.execute("ALTER TABLE event_files DROP COLUMN gift_grant_id")
    op.execute("DROP TABLE gift_redemptions, gift_codes")
    op.execute("ALTER TABLE entitlement_grants DROP COLUMN max_photos, DROP COLUMN max_bytes")
