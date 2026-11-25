"""Groups: groups, group_people, group_invites with forced RLS and SECURITY DEFINER functions.

Design: docs/adr/0004-groups-households-invites.md. Run as ``opendong_owner``.

The application role reaches a group's rows only when ``app.group_id`` names it **and**
``app_is_group_member()`` says that ``app.user_id`` is an active member. Everything that happens
before the caller is a member, or across groups, goes through the functions below. They run as
the owner, read the caller only from ``app_current_user_id()`` and are executable by
``opendong_app`` alone. ``my_group_export`` is the one function the ADR does not list: the data
export must contain memberships the user has left, which no policy shows.

Row locks are always taken in the order user, group, invite.

The downgrade drops the three tables and with them every group.

Revision ID: 0004_groups
Revises: 0003_profile
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0004_groups"
down_revision = "0003_profile"
branch_labels = None
depends_on = None

TABLES = ("groups", "group_people", "group_invites")
FUNCTIONS = (
    "app_is_group_member()",
    "group_create(text, integer)",
    "my_group_memberships()",
    "group_member_profiles()",
    "invite_code_lookup(bytea)",
    "invite_code_redeem(bytea)",
    "my_phone_invites()",
    "phone_invite_accept(uuid)",
    "phone_invite_decline(uuid)",
    "my_group_export()",
)

# The size limits of ADR-0004 that the functions enforce; app/groups/service.py has the same.
MAX_GROUPS_PER_USER = 30
MAX_PEOPLE_PER_GROUP = 100

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public"

# Shared end of the two joining functions. The caller's user row and the group row are locked,
# so neither count can change under it.
_JOIN = f"""
  IF (SELECT count(*) FROM public.group_people p
      WHERE p.user_id = v_user AND p.left_at IS NULL) >= {MAX_GROUPS_PER_USER}
     OR (SELECT count(*) FROM public.group_people p
         WHERE p.group_id = v_group AND p.left_at IS NULL) >= {MAX_PEOPLE_PER_GROUP} THEN
    RETURN QUERY SELECT 'limit'::text, NULL::uuid;
    RETURN;
  END IF;
  INSERT INTO public.group_people
    (id, group_id, kind, user_id, role, weight_permille, bearer_person_id)
    VALUES (v_person, v_group, 'member', v_user, 'member', 1000, v_person);
  UPDATE public.group_invites i SET uses = i.uses + 1 WHERE i.id = v_invite;
  RETURN QUERY SELECT 'joined'::text, v_group;
"""

_INVALID = "RETURN QUERY SELECT 'invalid'::text, NULL::uuid; RETURN;"


def _create_tables() -> None:
    op.execute(
        "CREATE TABLE groups ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 64), "
        "currency text NOT NULL DEFAULT 'IRT' CHECK (currency = 'IRT'), "
        "custodian_person_id uuid, "
        "created_by_user_id uuid NOT NULL REFERENCES users (id), "
        "created_at timestamptz NOT NULL DEFAULT now())"
    )
    op.execute(
        "CREATE TABLE group_people ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL REFERENCES groups (id), "
        "kind text NOT NULL CHECK (kind IN ('member', 'dependent')), "
        "user_id uuid REFERENCES users (id), "
        "display_name text CHECK (char_length(display_name) BETWEEN 1 AND 64), "
        "role text CHECK (role IN ('admin', 'member')), "
        "weight_permille integer NOT NULL CHECK (weight_permille BETWEEN 1 AND 1000), "
        "bearer_person_id uuid NOT NULL, "
        "guardian_person_id uuid, "
        "joined_at timestamptz NOT NULL DEFAULT now(), "
        "left_at timestamptz, "
        # Target of the composite keys: a reference can never leave its group.
        "CONSTRAINT group_people_in_group UNIQUE (group_id, id), "
        "CONSTRAINT group_people_bearer FOREIGN KEY (group_id, bearer_person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT group_people_guardian FOREIGN KEY (group_id, guardian_person_id) "
        "REFERENCES group_people (group_id, id), "
        # `role IS NOT NULL` is explicit: a NULL role would otherwise pass the CHECK.
        "CONSTRAINT group_people_kind_shape CHECK ("
        "(kind = 'member' AND user_id IS NOT NULL AND role IS NOT NULL "
        "AND display_name IS NULL AND guardian_person_id IS NULL) OR "
        "(kind = 'dependent' AND user_id IS NULL AND role IS NULL "
        "AND display_name IS NOT NULL AND guardian_person_id IS NOT NULL)))"
    )
    op.execute(
        "ALTER TABLE groups ADD CONSTRAINT groups_custodian "
        "FOREIGN KEY (id, custodian_person_id) REFERENCES group_people (group_id, id)"
    )
    # One active row per user and group; also the lookup of app_is_group_member().
    op.execute(
        "CREATE UNIQUE INDEX group_people_active_member ON group_people (group_id, user_id) "
        "WHERE left_at IS NULL"
    )
    op.execute("CREATE INDEX group_people_user ON group_people (user_id) WHERE user_id IS NOT NULL")
    op.execute(
        "CREATE TABLE group_invites ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL REFERENCES groups (id), "
        "kind text NOT NULL CHECK (kind IN ('code', 'phone')), "
        "code_hash bytea CHECK (octet_length(code_hash) = 32), "
        "phone text, "
        "max_uses integer NOT NULL CHECK (max_uses BETWEEN 1 AND 50), "
        "uses integer NOT NULL DEFAULT 0, "
        "created_by_person_id uuid NOT NULL, "
        "expires_at timestamptz NOT NULL, "
        "revoked_at timestamptz, "
        "declined_at timestamptz, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT group_invites_creator FOREIGN KEY (group_id, created_by_person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT group_invites_uses CHECK (uses >= 0 AND uses <= max_uses), "
        "CONSTRAINT group_invites_kind_shape CHECK ("
        "(kind = 'code' AND code_hash IS NOT NULL AND phone IS NULL) OR "
        "(kind = 'phone' AND phone IS NOT NULL AND code_hash IS NULL AND max_uses = 1)))"
    )
    op.execute("CREATE INDEX group_invites_group ON group_invites (group_id)")
    op.execute(
        "CREATE UNIQUE INDEX group_invites_code ON group_invites (code_hash) "
        "WHERE code_hash IS NOT NULL"
    )
    op.execute("CREATE INDEX group_invites_phone ON group_invites (phone) WHERE phone IS NOT NULL")
    # Re-inviting a number refreshes this row (ON CONFLICT).
    op.execute(
        "CREATE UNIQUE INDEX group_invites_open_phone ON group_invites (group_id, phone) "
        "WHERE phone IS NOT NULL AND revoked_at IS NULL"
    )


def _create_functions() -> None:
    op.execute(
        "CREATE FUNCTION app_is_group_member() RETURNS boolean LANGUAGE sql STABLE "
        f"{_DEFINER} AS $$ "
        "SELECT EXISTS (SELECT 1 FROM public.group_people p "
        "WHERE p.group_id = public.app_current_group_id() "
        "AND p.user_id = public.app_current_user_id() "
        "AND p.kind = 'member' AND p.left_at IS NULL) $$"
    )
    # outcome: created | limit | invalid (no live caller)
    op.execute(
        "CREATE FUNCTION group_create(p_name text, p_weight integer) "
        "RETURNS TABLE (outcome text, new_group_id uuid) LANGUAGE plpgsql "
        f"{_DEFINER} AS $$ "
        f"""
DECLARE
  v_user uuid := public.app_current_user_id();
  v_group uuid;
  v_person uuid := gen_random_uuid();
BEGIN
  PERFORM 1 FROM public.users u
    WHERE u.id = v_user AND u.deleted_at IS NULL FOR NO KEY UPDATE;
  IF NOT FOUND THEN {_INVALID} END IF;
  IF (SELECT count(*) FROM public.group_people p
      WHERE p.user_id = v_user AND p.left_at IS NULL) >= {MAX_GROUPS_PER_USER} THEN
    RETURN QUERY SELECT 'limit'::text, NULL::uuid;
    RETURN;
  END IF;
  INSERT INTO public.groups (name, created_by_user_id)
    VALUES (p_name, v_user) RETURNING id INTO v_group;
  INSERT INTO public.group_people
    (id, group_id, kind, user_id, role, weight_permille, bearer_person_id)
    VALUES (v_person, v_group, 'member', v_user, 'admin', p_weight, v_person);
  RETURN QUERY SELECT 'created'::text, v_group;
END $$"""
    )
    op.execute(
        "CREATE FUNCTION my_group_memberships() "
        "RETURNS TABLE (group_id uuid, person_id uuid, role text) LANGUAGE sql STABLE "
        f"{_DEFINER} AS $$ "
        "SELECT p.group_id, p.id, p.role FROM public.group_people p "
        "WHERE p.user_id = public.app_current_user_id() "
        "AND p.kind = 'member' AND p.left_at IS NULL "
        "ORDER BY p.joined_at, p.id $$"
    )
    op.execute(
        "CREATE FUNCTION group_member_profiles() "
        "RETURNS TABLE (person_id uuid, display_name text, avatar_key text, deleted boolean) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT p.id, "
        "CASE WHEN u.deleted_at IS NULL THEN u.display_name END, "
        "CASE WHEN u.deleted_at IS NULL THEN u.avatar_key END, "
        "u.deleted_at IS NOT NULL "
        "FROM public.group_people p JOIN public.users u ON u.id = p.user_id "
        "WHERE p.group_id = public.app_current_group_id() "
        "AND p.kind = 'member' AND p.left_at IS NULL "
        "AND public.app_is_group_member() $$"
    )
    op.execute(
        "CREATE FUNCTION invite_code_lookup(p_code_hash bytea) "
        "RETURNS TABLE (group_name text, member_count integer, expires_at timestamptz, "
        f"already_member boolean) LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT g.name, m.members, i.expires_at, m.mine "
        "FROM public.group_invites i "
        "JOIN public.groups g ON g.id = i.group_id "
        "CROSS JOIN LATERAL (SELECT count(*)::integer AS members, "
        "COALESCE(bool_or(p.user_id = public.app_current_user_id()), false) AS mine "
        "FROM public.group_people p WHERE p.group_id = i.group_id "
        "AND p.kind = 'member' AND p.left_at IS NULL) m "
        "WHERE i.kind = 'code' AND i.code_hash = p_code_hash AND i.revoked_at IS NULL "
        "AND i.expires_at > now() AND i.uses < i.max_uses AND m.members > 0 "
        "AND EXISTS (SELECT 1 FROM public.users u "
        "WHERE u.id = public.app_current_user_id() AND u.deleted_at IS NULL) $$"
    )
    # outcome: joined | member | limit | invalid
    op.execute(
        "CREATE FUNCTION invite_code_redeem(p_code_hash bytea) "
        "RETURNS TABLE (outcome text, joined_group_id uuid) LANGUAGE plpgsql "
        f"{_DEFINER} AS $$ "
        f"""
DECLARE
  v_user uuid := public.app_current_user_id();
  v_invite uuid;
  v_group uuid;
  v_person uuid := gen_random_uuid();
BEGIN
  PERFORM 1 FROM public.users u
    WHERE u.id = v_user AND u.deleted_at IS NULL FOR NO KEY UPDATE;
  IF NOT FOUND THEN {_INVALID} END IF;
  SELECT i.id, i.group_id INTO v_invite, v_group FROM public.group_invites i
    WHERE i.kind = 'code' AND i.code_hash = p_code_hash;
  IF NOT FOUND THEN {_INVALID} END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  -- Locked and checked again: a concurrent redeem or revocation is visible now.
  PERFORM 1 FROM public.group_invites i
    WHERE i.id = v_invite AND i.revoked_at IS NULL AND i.expires_at > now()
    AND i.uses < i.max_uses FOR UPDATE;
  IF NOT FOUND THEN {_INVALID} END IF;
  IF NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = v_group AND p.kind = 'member' AND p.left_at IS NULL) THEN
    {_INVALID}
  END IF;
  IF EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = v_group AND p.user_id = v_user AND p.left_at IS NULL) THEN
    RETURN QUERY SELECT 'member'::text, v_group;
    RETURN;
  END IF;
{_JOIN}
END $$"""
    )
    # The caller's own number is read from `users` here, never passed in.
    op.execute(
        "CREATE FUNCTION my_phone_invites() "
        "RETURNS TABLE (invite_id uuid, group_name text, invited_by text, "
        f"expires_at timestamptz) LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT i.id, g.name, "
        "CASE WHEN iu.deleted_at IS NULL THEN iu.display_name END, i.expires_at "
        "FROM public.users me "
        "JOIN public.group_invites i ON i.phone = me.phone_e164 "
        "JOIN public.groups g ON g.id = i.group_id "
        "JOIN public.group_people c ON c.id = i.created_by_person_id "
        "LEFT JOIN public.users iu ON iu.id = c.user_id "
        "WHERE me.id = public.app_current_user_id() AND me.deleted_at IS NULL "
        "AND i.kind = 'phone' AND i.revoked_at IS NULL AND i.declined_at IS NULL "
        "AND i.expires_at > now() AND i.uses < i.max_uses "
        "AND EXISTS (SELECT 1 FROM public.group_people p WHERE p.group_id = i.group_id "
        "AND p.kind = 'member' AND p.left_at IS NULL) "
        "ORDER BY i.created_at DESC, i.id $$"
    )
    # outcome: joined | member | limit | invalid
    op.execute(
        "CREATE FUNCTION phone_invite_accept(p_invite_id uuid) "
        "RETURNS TABLE (outcome text, joined_group_id uuid) LANGUAGE plpgsql "
        f"{_DEFINER} AS $$ "
        f"""
DECLARE
  v_user uuid := public.app_current_user_id();
  v_phone text;
  v_invite uuid;
  v_group uuid;
  v_open boolean;
  v_person uuid := gen_random_uuid();
BEGIN
  SELECT u.phone_e164 INTO v_phone FROM public.users u
    WHERE u.id = v_user AND u.deleted_at IS NULL FOR NO KEY UPDATE;
  IF NOT FOUND THEN {_INVALID} END IF;
  SELECT i.id, i.group_id INTO v_invite, v_group FROM public.group_invites i
    WHERE i.id = p_invite_id AND i.kind = 'phone' AND i.phone = v_phone;
  IF NOT FOUND THEN {_INVALID} END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  SELECT i.uses < i.max_uses INTO v_open FROM public.group_invites i
    WHERE i.id = v_invite AND i.phone = v_phone AND i.revoked_at IS NULL
    AND i.declined_at IS NULL AND i.expires_at > now() FOR UPDATE;
  IF NOT FOUND THEN {_INVALID} END IF;
  IF EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = v_group AND p.user_id = v_user AND p.left_at IS NULL) THEN
    -- Already in: the invite is answered. Also makes a repeated accept succeed.
    UPDATE public.group_invites i SET uses = i.max_uses WHERE i.id = v_invite;
    RETURN QUERY SELECT 'member'::text, v_group;
    RETURN;
  END IF;
  IF NOT v_open OR NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = v_group AND p.kind = 'member' AND p.left_at IS NULL) THEN
    {_INVALID}
  END IF;
{_JOIN}
END $$"""
    )
    op.execute(
        "CREATE FUNCTION phone_invite_decline(p_invite_id uuid) RETURNS boolean "
        f"LANGUAGE sql {_DEFINER} AS $$ "
        "WITH declined AS ("
        "UPDATE public.group_invites i SET declined_at = now() "
        "FROM public.users me "
        "WHERE me.id = public.app_current_user_id() AND me.deleted_at IS NULL "
        "AND i.id = p_invite_id AND i.kind = 'phone' AND i.phone = me.phone_e164 "
        "AND i.revoked_at IS NULL AND i.declined_at IS NULL AND i.expires_at > now() "
        "AND i.uses < i.max_uses RETURNING i.id) "
        "SELECT EXISTS (SELECT 1 FROM declined) $$"
    )
    # One row per (membership, guarded dependent); a membership without dependents has one row
    # with NULL dependent columns.
    op.execute(
        "CREATE FUNCTION my_group_export() "
        "RETURNS TABLE (person_id uuid, group_id uuid, group_name text, role text, "
        "weight_permille integer, joined_at timestamptz, left_at timestamptz, "
        "dependent_name text, dependent_weight_permille integer, "
        f"dependent_left_at timestamptz) LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT p.id, p.group_id, g.name, p.role, p.weight_permille, p.joined_at, p.left_at, "
        "d.display_name, d.weight_permille, d.left_at "
        "FROM public.group_people p "
        "JOIN public.groups g ON g.id = p.group_id "
        "LEFT JOIN public.group_people d ON d.group_id = p.group_id "
        "AND d.guardian_person_id = p.id AND d.kind = 'dependent' "
        "WHERE p.user_id = public.app_current_user_id() AND p.kind = 'member' "
        "ORDER BY p.joined_at, p.id, d.joined_at, d.id $$"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO opendong_app")


def upgrade() -> None:
    _create_tables()
    _create_functions()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )
        column = "id" if table == "groups" else "group_id"
        condition = f"{column} = app_current_group_id() AND app_is_group_member()"
        op.execute(
            f"CREATE POLICY {table}_app ON {table} TO opendong_app "
            f"USING ({condition}) WITH CHECK ({condition})"
        )
    # No DELETE anywhere (left_at / revoked_at). Groups are created only by group_create.
    op.execute("GRANT SELECT, UPDATE ON groups TO opendong_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON group_people TO opendong_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON group_invites TO opendong_app")


def downgrade() -> None:
    # Tables first: their policies depend on app_is_group_member().
    op.execute("DROP TABLE group_invites, group_people, groups")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
