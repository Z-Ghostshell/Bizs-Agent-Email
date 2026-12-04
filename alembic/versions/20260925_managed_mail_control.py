"""managed mail control plane

Revision ID: hysp026
Revises: hysp025
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp026"
down_revision: str | None = "hysp025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _lock_legacy_address_tables() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("SET LOCAL lock_timeout = '30s'"))
        bind.execute(
            sa.text(
                "LOCK TABLE users, user_email_aliases, mail_groups, mail_group_aliases, mailboxes, deleted_mail_messages IN SHARE ROW EXCLUSIVE MODE"
            )
        )


def _canonical_address_sql(expression: str) -> str:
    """Canonicalize legacy addresses under the ASCII-only storage contract."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        return f"lower(btrim({expression}, E' \\t\\n\\r\\f' || chr(11)))"
    return f"lower(trim({expression}))"


def _as_text_sql(expression: str) -> str:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        return f"{expression}::text"
    return f"CAST({expression} AS TEXT)"


def _canonicalize_legacy_address_columns() -> None:
    """Persist the same canonical values used as authoritative registry keys."""
    bind = op.get_bind()
    for table in ("users", "user_email_aliases", "mail_groups", "mail_group_aliases"):
        canonical = _canonical_address_sql("email")
        bind.execute(sa.text(f"UPDATE {table} SET email = {canonical} WHERE email <> {canonical}"))
    mailbox_address = _canonical_address_sql("normalized_address")
    bind.execute(sa.text(f"UPDATE mailboxes SET normalized_address = {mailbox_address} WHERE normalized_address <> {mailbox_address}"))
    tombstone_address = _canonical_address_sql("mailbox_normalized_address")
    bind.execute(
        sa.text(
            "UPDATE deleted_mail_messages AS d "
            "SET mailbox_normalized_address = m.normalized_address "
            "FROM mailboxes AS m "
            "WHERE d.mailbox_id = m.id "
            "AND d.mailbox_normalized_address IS NULL"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE deleted_mail_messages "
            f"SET mailbox_normalized_address = {tombstone_address} "
            "WHERE mailbox_normalized_address IS NOT NULL "
            f"AND mailbox_normalized_address <> {tombstone_address}"
        )
    )


def _assert_legacy_addresses_are_ascii() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    invalid: list[str] = []
    for table, column in (
        ("users", "email"),
        ("user_email_aliases", "email"),
        ("mail_groups", "email"),
        ("mail_group_aliases", "email"),
        ("mailboxes", "normalized_address"),
        ("deleted_mail_messages", "mailbox_normalized_address"),
    ):
        found = bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE octet_length({column}) <> char_length({column}))"))
        if found:
            invalid.append(f"{table}.{column}")
    if invalid:
        raise RuntimeError("Cannot backfill address registry; non-ASCII legacy addresses: " + ", ".join(invalid))


def _assert_mailbox_projection_ownership() -> None:
    """Fail closed when a mailbox holder disagrees with its canonical owner."""
    bind = op.get_bind()
    user_address = _canonical_address_sql("email")
    alias_address = _canonical_address_sql("email")
    mailbox_address = _canonical_address_sql("normalized_address")
    mismatch = bind.execute(
        sa.text(
            f"""
            WITH personal_owners AS (
                SELECT {user_address} AS address, id AS user_id
                  FROM users
                UNION ALL
                SELECT {alias_address}, user_id
                  FROM user_email_aliases
            )
            SELECT m.id, {mailbox_address} AS address,
                   m.current_user_id, p.user_id AS expected_user_id
              FROM mailboxes AS m
              LEFT JOIN personal_owners AS p
                ON p.address = {mailbox_address}
             WHERE m.current_user_id IS DISTINCT FROM p.user_id
             ORDER BY m.id
             LIMIT 1
            """
        )
    ).first()
    if mismatch:
        mailbox_id, address, current_user_id, expected_user_id = mismatch
        raise RuntimeError(
            "Cannot backfill address registry; mailbox projection ownership "
            f"mismatch for {address} (mailbox {mailbox_id}, holder "
            f"{current_user_id}, expected {expected_user_id})"
        )


def _assert_tombstone_mailbox_addresses_match() -> None:
    """Reject linked tombstones that identify a different mailbox address."""
    bind = op.get_bind()
    tombstone_address = _canonical_address_sql("d.mailbox_normalized_address")
    mailbox_address = _canonical_address_sql("m.normalized_address")
    mismatch = bind.execute(
        sa.text(
            f"""
            SELECT d.id, {tombstone_address} AS tombstone_address,
                   {mailbox_address} AS mailbox_address
              FROM deleted_mail_messages AS d
              JOIN mailboxes AS m ON m.id = d.mailbox_id
             WHERE d.mailbox_normalized_address IS NOT NULL
               AND {tombstone_address} <> {mailbox_address}
             ORDER BY d.id
             LIMIT 1
            """
        )
    ).first()
    if mismatch:
        tombstone_id, tombstone, mailbox = mismatch
        raise RuntimeError(
            f"Cannot canonicalize deleted-mail tombstone; linked mailbox address mismatch for tombstone {tombstone_id} ({tombstone} != {mailbox})"
        )


def _retire_empty_group_addresses_held_by_personal_owners() -> None:
    """Drop empty group copies of an address a single personal owner already holds.

    Reserved handles were first attached to a shared group and later claimed as
    aliases of the platform user. Inbound routing and mailbox projections already
    follow that personal owner. The registry allows one owner, so those empty
    group rows are removed before the collision check. A group that still has
    threads, messages, rules, or outbound logs is left in place and fails closed.
    """
    bind = op.get_bind()
    user_address = _canonical_address_sql("email")
    alias_address = _canonical_address_sql("email")
    group_address = _canonical_address_sql("g.email")
    group_alias_address = _canonical_address_sql("a.email")
    alias_email = _canonical_address_sql("email")
    mailbox_address = _canonical_address_sql("m.normalized_address")
    user_id = _as_text_sql("id")
    alias_user_id = _as_text_sql("user_id")
    mailbox_holder = _as_text_sql("m.current_user_id")
    bind.execute(sa.text("DROP TABLE IF EXISTS superseded_groups"))
    bind.execute(sa.text("DROP TABLE IF EXISTS superseded_group_addresses"))
    bind.execute(sa.text("CREATE TEMPORARY TABLE superseded_group_addresses (address VARCHAR(320) PRIMARY KEY)"))
    bind.execute(
        sa.text(
            f"""
            INSERT INTO superseded_group_addresses (address)
            WITH personal AS (
                SELECT {user_address} AS address, {user_id} AS user_id FROM users
                UNION ALL
                SELECT {alias_address}, {alias_user_id} FROM user_email_aliases
            ),
            unique_personal AS (
                SELECT address, min(user_id) AS user_id
                  FROM personal
                 GROUP BY address
                HAVING count(DISTINCT user_id) = 1
            )
            SELECT u.address
              FROM unique_personal AS u
             WHERE (
                    EXISTS (
                        SELECT 1 FROM mail_groups AS g
                         WHERE {group_address} = u.address
                    )
                    OR EXISTS (
                        SELECT 1 FROM mail_group_aliases AS a
                         WHERE {group_alias_address} = u.address
                    )
                   )
               AND NOT EXISTS (
                    SELECT 1
                      FROM mailboxes AS m
                     WHERE {mailbox_address} = u.address
                       AND (
                            m.current_user_id IS NULL
                            OR {mailbox_holder} <> u.user_id
                       )
                   )
            """
        )
    )
    bind.execute(sa.text("CREATE TEMPORARY TABLE superseded_groups (id BIGINT PRIMARY KEY)"))
    bind.execute(
        sa.text(
            f"""
            INSERT INTO superseded_groups (id)
            SELECT g.id
              FROM mail_groups AS g
             WHERE {group_address} IN (SELECT address FROM superseded_group_addresses)
               AND NOT EXISTS (SELECT 1 FROM email_threads AS t WHERE t.group_id = g.id)
               AND NOT EXISTS (SELECT 1 FROM mail_messages AS msg WHERE msg.group_id = g.id)
               AND NOT EXISTS (SELECT 1 FROM email_rules AS r WHERE r.group_id = g.id)
               AND NOT EXISTS (
                    SELECT 1 FROM system_outbound_operation_logs AS lg WHERE lg.group_id = g.id
               )
               AND NOT EXISTS (
                    SELECT 1
                      FROM mail_group_aliases AS a
                     WHERE a.group_id = g.id
                       AND {group_alias_address} NOT IN (
                            SELECT address FROM superseded_group_addresses
                       )
               )
            """
        )
    )
    bind.execute(sa.text("DELETE FROM mail_group_members WHERE group_id IN (SELECT id FROM superseded_groups)"))
    bind.execute(sa.text("DELETE FROM mail_groups WHERE id IN (SELECT id FROM superseded_groups)"))
    bind.execute(
        sa.text(
            f"""
            DELETE FROM mail_group_aliases
             WHERE {alias_email} IN (SELECT address FROM superseded_group_addresses)
            """
        )
    )
    bind.execute(sa.text("DROP TABLE IF EXISTS superseded_groups"))
    bind.execute(sa.text("DROP TABLE IF EXISTS superseded_group_addresses"))


def _assert_legacy_addresses_do_not_collide() -> None:
    bind = op.get_bind()
    user_address = _canonical_address_sql("email")
    alias_address = _canonical_address_sql("email")
    group_address = _canonical_address_sql("email")
    group_alias_address = _canonical_address_sql("email")
    mailbox_address = _canonical_address_sql("normalized_address")
    row_id = _as_text_sql("id")
    collisions = bind.execute(
        sa.text(
            f"""
            WITH sources AS (
                SELECT {user_address} AS address, 'user_primary' AS kind, {row_id} AS source_ref FROM users
                UNION ALL
                SELECT {alias_address}, 'user_alias', {row_id} FROM user_email_aliases
                UNION ALL
                SELECT {group_address}, 'group_primary', {row_id} FROM mail_groups
                UNION ALL
                SELECT {group_alias_address}, 'group_alias', {row_id} FROM mail_group_aliases
            )
            SELECT address, count(*) AS owner_count
              FROM sources
             GROUP BY address
            HAVING count(*) > 1
             ORDER BY address
             LIMIT 20
            """
        )
    ).fetchall()
    if collisions:
        detail = ", ".join(f"{address} ({count})" for address, count in collisions)
        raise RuntimeError(f"Cannot backfill address registry; duplicate canonical owners: {detail}")

    mailbox_collisions = bind.execute(
        sa.text(
            f"""
            SELECT {mailbox_address} AS address, count(*) AS mailbox_count
              FROM mailboxes
             GROUP BY address
            HAVING count(*) > 1
             ORDER BY address
             LIMIT 20
            """
        )
    ).fetchall()
    if mailbox_collisions:
        detail = ", ".join(f"{address} ({count})" for address, count in mailbox_collisions)
        raise RuntimeError("Cannot canonicalize mailbox projections; duplicate addresses: " + detail)


def _install_legacy_registry_triggers() -> None:
    """Protect the registry while older application versions remain deployed."""
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    bind.execute(
        sa.text(
            """
            CREATE FUNCTION hysp_mail_claim_legacy_registry_v1(
                raw_address text,
                expected_owner_kind text,
                expected_owner_ref text,
                expected_source_ref text
            ) RETURNS void
            LANGUAGE plpgsql
            AS $$
            DECLARE
                normalized text := lower(btrim(raw_address, E' \\t\\n\\r\\f' || chr(11)));
            BEGIN
                INSERT INTO address_registry (
                    normalized_address, state, address_kind, owner_kind, owner_ref,
                    source_ref, revision, policy_version, created_at, updated_at
                ) VALUES (
                    normalized, 'assigned', 'legacy', expected_owner_kind,
                    expected_owner_ref, expected_source_ref, 1, 'legacy-v1', now(), now()
                )
                ON CONFLICT (normalized_address) DO NOTHING;

                PERFORM 1
                  FROM address_registry
                 WHERE normalized_address = normalized
                   AND state = 'assigned'
                   AND address_kind = 'legacy'
                   AND owner_kind = expected_owner_kind
                   AND owner_ref = expected_owner_ref
                   AND source_ref = expected_source_ref
                   AND revision = 1
                   AND policy_version = 'legacy-v1'
                   AND service_identity_id IS NULL
                   AND organization_ref IS NULL
                   AND beneficiary_ref IS NULL
                   AND claim_id IS NULL
                   AND managed_resource_ref IS NULL
                   AND reservation_expires_at IS NULL
                   AND recovery_expires_at IS NULL
                   AND retired_at IS NULL
                   FOR UPDATE;
                IF NOT FOUND THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23505',
                        CONSTRAINT = 'address_registry_pkey',
                        MESSAGE = format('address %s is already occupied', normalized);
                END IF;
            END;
            $$
            """
        )
    )
    bind.execute(
        sa.text(
            """
            CREATE FUNCTION hysp_mail_release_legacy_registry_v1(
                raw_address text,
                expected_owner_kind text,
                expected_owner_ref text,
                expected_source_ref text
            ) RETURNS void
            LANGUAGE plpgsql
            AS $$
            DECLARE
                normalized text := lower(btrim(raw_address, E' \\t\\n\\r\\f' || chr(11)));
            BEGIN
                DELETE FROM address_registry
                 WHERE normalized_address = normalized
                   AND state = 'assigned'
                   AND address_kind = 'legacy'
                   AND owner_kind = expected_owner_kind
                   AND owner_ref = expected_owner_ref
                   AND source_ref = expected_source_ref
                   AND revision = 1
                   AND policy_version = 'legacy-v1'
                   AND service_identity_id IS NULL
                   AND organization_ref IS NULL
                   AND beneficiary_ref IS NULL
                   AND claim_id IS NULL
                   AND managed_resource_ref IS NULL
                   AND reservation_expires_at IS NULL
                   AND recovery_expires_at IS NULL
                   AND retired_at IS NULL;
                IF FOUND THEN
                    RETURN;
                END IF;

                PERFORM 1
                  FROM address_registry
                 WHERE normalized_address = normalized
                   FOR UPDATE;
                IF FOUND THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23505',
                        CONSTRAINT = 'address_registry_pkey',
                        MESSAGE = format('address %s ownership changed', normalized);
                END IF;
            END;
            $$
            """
        )
    )
    bind.execute(
        sa.text(
            """
            CREATE FUNCTION hysp_mail_canonicalize_legacy_email_v1() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                IF octet_length(NEW.email) <> char_length(NEW.email) THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        CONSTRAINT = 'ck_legacy_address_ascii',
                        MESSAGE = 'legacy account addresses must contain only ASCII characters';
                END IF;
                NEW.email := lower(btrim(NEW.email, E' \\t\\n\\r\\f' || chr(11)));
                RETURN NEW;
            END;
            $$
            """
        )
    )
    bind.execute(
        sa.text(
            """
            CREATE FUNCTION hysp_mail_canonicalize_mailbox_address_v1() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                IF octet_length(NEW.normalized_address)
                   <> char_length(NEW.normalized_address) THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        CONSTRAINT = 'ck_mailbox_address_ascii',
                        MESSAGE = 'mailbox addresses must contain only ASCII characters';
                END IF;
                NEW.normalized_address := lower(
                    btrim(NEW.normalized_address, E' \\t\\n\\r\\f' || chr(11))
                );
                RETURN NEW;
            END;
            $$
            """
        )
    )
    bind.execute(
        sa.text(
            """
            CREATE FUNCTION hysp_mail_canonicalize_tombstone_address_v1() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                IF NEW.mailbox_normalized_address IS NULL THEN
                    RETURN NEW;
                END IF;
                IF octet_length(NEW.mailbox_normalized_address)
                   <> char_length(NEW.mailbox_normalized_address) THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        CONSTRAINT = 'ck_tombstone_mailbox_address_ascii',
                        MESSAGE = 'tombstone mailbox addresses must contain only ASCII characters';
                END IF;
                NEW.mailbox_normalized_address := lower(
                    btrim(
                        NEW.mailbox_normalized_address,
                        E' \t\n\r\f' || chr(11)
                    )
                );
                RETURN NEW;
            END;
            $$
            """
        )
    )
    bind.execute(
        sa.text(
            """
            CREATE FUNCTION hysp_mail_sync_legacy_registry_v1() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            DECLARE
                old_row jsonb;
                new_row jsonb;
                old_address text;
                new_address text;
                old_owner_ref text;
                new_owner_ref text;
                old_source_ref text;
                new_source_ref text;
                expected_owner_kind text := TG_ARGV[0];
                owner_column text := TG_ARGV[1];
                source_column text := TG_ARGV[2];
            BEGIN
                IF TG_OP <> 'INSERT' THEN
                    old_row := to_jsonb(OLD);
                    old_address := lower(btrim(old_row ->> 'email', E' \\t\\n\\r\\f' || chr(11)));
                    old_owner_ref := old_row ->> owner_column;
                    old_source_ref := old_row ->> source_column;
                END IF;
                IF TG_OP <> 'DELETE' THEN
                    new_row := to_jsonb(NEW);
                    new_address := lower(btrim(new_row ->> 'email', E' \\t\\n\\r\\f' || chr(11)));
                    new_owner_ref := new_row ->> owner_column;
                    new_source_ref := new_row ->> source_column;
                END IF;

                IF TG_OP = 'INSERT' THEN
                    PERFORM hysp_mail_claim_legacy_registry_v1(
                        new_address, expected_owner_kind, new_owner_ref, new_source_ref
                    );
                ELSIF TG_OP = 'DELETE' THEN
                    PERFORM hysp_mail_release_legacy_registry_v1(
                        old_address, expected_owner_kind, old_owner_ref, old_source_ref
                    );
                ELSE
                    IF old_owner_ref IS DISTINCT FROM new_owner_ref
                       OR old_source_ref IS DISTINCT FROM new_source_ref THEN
                        RAISE EXCEPTION USING
                            ERRCODE = '23514',
                            MESSAGE = 'legacy address owner identity cannot be updated';
                    END IF;
                    PERFORM hysp_mail_claim_legacy_registry_v1(
                        new_address, expected_owner_kind, new_owner_ref, new_source_ref
                    );
                    IF old_address IS DISTINCT FROM new_address THEN
                        PERFORM hysp_mail_release_legacy_registry_v1(
                            old_address, expected_owner_kind, old_owner_ref, old_source_ref
                        );
                    END IF;
                END IF;
                RETURN NULL;
            END;
            $$
            """
        )
    )

    trigger_specs = (
        (
            "users",
            "trg_users_address_canonical",
            "trg_users_address_registry",
            "user_primary",
            "id",
            "id",
        ),
        (
            "user_email_aliases",
            "trg_user_aliases_address_canonical",
            "trg_user_aliases_address_registry",
            "user_alias",
            "user_id",
            "id",
        ),
        (
            "mail_groups",
            "trg_mail_groups_address_canonical",
            "trg_mail_groups_address_registry",
            "group_primary",
            "id",
            "id",
        ),
        (
            "mail_group_aliases",
            "trg_group_aliases_address_canonical",
            "trg_group_aliases_address_registry",
            "group_alias",
            "group_id",
            "id",
        ),
    )
    for table, canonical_trigger, registry_trigger, owner_kind, owner_column, source_column in trigger_specs:
        bind.execute(
            sa.text(
                f"""
                CREATE TRIGGER {canonical_trigger}
                BEFORE INSERT OR UPDATE OF email ON {table}
                FOR EACH ROW EXECUTE FUNCTION hysp_mail_canonicalize_legacy_email_v1()
                """
            )
        )
        bind.execute(
            sa.text(
                f"""
                CREATE CONSTRAINT TRIGGER {registry_trigger}
                AFTER INSERT OR UPDATE OR DELETE ON {table}
                DEFERRABLE INITIALLY DEFERRED
                FOR EACH ROW EXECUTE FUNCTION hysp_mail_sync_legacy_registry_v1(
                    '{owner_kind}', '{owner_column}', '{source_column}'
                )
                """
            )
        )
    bind.execute(
        sa.text(
            """
            CREATE TRIGGER trg_mailboxes_address_canonical
            BEFORE INSERT OR UPDATE OF normalized_address ON mailboxes
            FOR EACH ROW EXECUTE FUNCTION hysp_mail_canonicalize_mailbox_address_v1()
            """
        )
    )
    bind.execute(
        sa.text(
            """
            CREATE TRIGGER trg_tombstones_address_canonical
            BEFORE INSERT OR UPDATE OF mailbox_normalized_address
            ON deleted_mail_messages
            FOR EACH ROW EXECUTE FUNCTION hysp_mail_canonicalize_tombstone_address_v1()
            """
        )
    )


def _drop_legacy_registry_triggers() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table, trigger in (
        ("users", "trg_users_address_registry"),
        ("users", "trg_users_address_canonical"),
        ("user_email_aliases", "trg_user_aliases_address_registry"),
        ("user_email_aliases", "trg_user_aliases_address_canonical"),
        ("mail_groups", "trg_mail_groups_address_registry"),
        ("mail_groups", "trg_mail_groups_address_canonical"),
        ("mail_group_aliases", "trg_group_aliases_address_registry"),
        ("mail_group_aliases", "trg_group_aliases_address_canonical"),
        ("mailboxes", "trg_mailboxes_address_canonical"),
        ("deleted_mail_messages", "trg_tombstones_address_canonical"),
    ):
        bind.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger} ON {table}"))
    bind.execute(sa.text("DROP FUNCTION IF EXISTS hysp_mail_sync_legacy_registry_v1()"))
    bind.execute(sa.text("DROP FUNCTION IF EXISTS hysp_mail_canonicalize_tombstone_address_v1()"))
    bind.execute(sa.text("DROP FUNCTION IF EXISTS hysp_mail_canonicalize_mailbox_address_v1()"))
    bind.execute(sa.text("DROP FUNCTION IF EXISTS hysp_mail_canonicalize_legacy_email_v1()"))
    bind.execute(sa.text("DROP FUNCTION IF EXISTS hysp_mail_release_legacy_registry_v1(text, text, text, text)"))
    bind.execute(sa.text("DROP FUNCTION IF EXISTS hysp_mail_claim_legacy_registry_v1(text, text, text, text)"))


def upgrade() -> None:
    op.create_table(
        "platform_service_identities",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("credential_hash", sa.String(length=64), nullable=False),
        sa.Column("credential_prefix", sa.String(length=20), nullable=False),
        sa.Column("scopes", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("allowed_domain", sa.String(length=255), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("resource_prefix", sa.String(length=120), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("allowed_domain = lower(allowed_domain)", name="ck_platform_identity_domain_lower"),
        sa.CheckConstraint("revision >= 1", name="ck_platform_identity_revision_positive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("credential_hash"),
        sa.UniqueConstraint("credential_prefix"),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_platform_identity_active", "platform_service_identities", ["is_active", "revoked_at"])

    op.create_table(
        "address_claims",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("service_identity_id", sa.BigInteger(), nullable=False),
        sa.Column("normalized_address", sa.String(length=320), nullable=False),
        sa.Column("local_part", sa.String(length=64), nullable=False),
        sa.Column("domain", sa.String(length=255), nullable=False),
        sa.Column("organization_ref", sa.String(length=255), nullable=False),
        sa.Column("beneficiary_ref", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("review_class", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending','approved','rejected','cancelled','expired')",
            name="ck_address_claim_status",
        ),
        sa.ForeignKeyConstraint(["service_identity_id"], ["platform_service_identities.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_address_claims_service_identity_id", "address_claims", ["service_identity_id"])
    op.create_index("ix_address_claim_address_created", "address_claims", ["normalized_address", "created_at"])
    op.create_index("ix_address_claim_identity_org", "address_claims", ["service_identity_id", "organization_ref"])

    op.create_table(
        "address_claim_reviews",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("claim_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("actor_ref", sa.String(length=255), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["claim_id"], ["address_claims.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_address_claim_reviews_claim_id", "address_claim_reviews", ["claim_id"])
    op.create_index("ix_address_claim_review_claim_created", "address_claim_reviews", ["claim_id", "created_at"])

    op.create_table(
        "address_registry",
        sa.Column("normalized_address", sa.String(length=320), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("address_kind", sa.String(length=32), nullable=False),
        sa.Column("owner_kind", sa.String(length=32), nullable=True),
        sa.Column("owner_ref", sa.String(length=255), nullable=True),
        sa.Column("source_ref", sa.String(length=255), nullable=True),
        sa.Column("service_identity_id", sa.BigInteger(), nullable=True),
        sa.Column("organization_ref", sa.String(length=255), nullable=True),
        sa.Column("beneficiary_ref", sa.String(length=255), nullable=True),
        sa.Column("claim_id", sa.BigInteger(), nullable=True),
        sa.Column("managed_resource_ref", sa.String(length=255), nullable=True),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("reservation_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recovery_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("normalized_address = lower(normalized_address)", name="ck_address_registry_lower"),
        sa.CheckConstraint(
            "state IN ('reserved','assigned','recovery_hold','retired')",
            name="ck_address_registry_state",
        ),
        sa.ForeignKeyConstraint(["claim_id"], ["address_claims.id"]),
        sa.ForeignKeyConstraint(["service_identity_id"], ["platform_service_identities.id"]),
        sa.PrimaryKeyConstraint("normalized_address"),
    )
    op.create_index("ix_address_registry_claim_id", "address_registry", ["claim_id"])
    op.create_index("ix_address_registry_service_identity_id", "address_registry", ["service_identity_id"])
    op.create_index("ix_address_registry_owner", "address_registry", ["owner_kind", "owner_ref"])
    op.create_index("ix_address_registry_reservation_expiry", "address_registry", ["state", "reservation_expires_at"])

    op.create_table(
        "managed_mail_resources",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("service_identity_id", sa.BigInteger(), nullable=False),
        sa.Column("platform_resource_ref", sa.String(length=255), nullable=False),
        sa.Column("normalized_address", sa.String(length=320), nullable=False),
        sa.Column("provisioning_claim_id", sa.BigInteger(), nullable=False),
        sa.Column("organization_ref", sa.String(length=255), nullable=False),
        sa.Column("beneficiary_ref", sa.String(length=255), nullable=False),
        sa.Column("lifecycle_state", sa.String(length=24), nullable=False),
        sa.Column("safety_suspension_mode", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("current_epoch_id", sa.BigInteger(), nullable=True),
        sa.Column("applied_entitlement_revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column("term_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_access_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recovery_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purging_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "lifecycle_state IN ('provisioning','active','read_only','purging','purged','retired')",
            name="ck_managed_resource_state",
        ),
        sa.CheckConstraint(
            "safety_suspension_mode IN ('none','outbound','all')",
            name="ck_managed_resource_safety_suspension",
        ),
        sa.ForeignKeyConstraint(["normalized_address"], ["address_registry.normalized_address"]),
        sa.ForeignKeyConstraint(["provisioning_claim_id"], ["address_claims.id"]),
        sa.ForeignKeyConstraint(["service_identity_id"], ["platform_service_identities.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("normalized_address"),
        sa.UniqueConstraint("provisioning_claim_id"),
        sa.UniqueConstraint("service_identity_id", "platform_resource_ref", name="uq_managed_resource_identity_ref"),
    )
    op.create_index("ix_managed_mail_resources_service_identity_id", "managed_mail_resources", ["service_identity_id"])
    op.create_index("ix_managed_resource_identity_org", "managed_mail_resources", ["service_identity_id", "organization_ref"])

    op.create_table(
        "managed_mail_epochs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("resource_id", sa.BigInteger(), nullable=False),
        sa.Column("epoch_number", sa.Integer(), nullable=False),
        sa.Column("beneficiary_ref", sa.String(length=255), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sealed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_purge_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('provisioning','active','sealed','purging','purged')", name="ck_managed_mail_epoch_state"),
        sa.ForeignKeyConstraint(["resource_id"], ["managed_mail_resources.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("resource_id", "epoch_number", name="uq_managed_mail_epoch_number"),
    )
    op.create_index("ix_managed_mail_epochs_resource_id", "managed_mail_epochs", ["resource_id"])
    op.create_index("ix_managed_mail_epoch_resource_state", "managed_mail_epochs", ["resource_id", "state"])
    op.create_index(
        "uq_managed_mail_active_epoch",
        "managed_mail_epochs",
        ["resource_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('provisioning', 'active')"),
        sqlite_where=sa.text("state IN ('provisioning', 'active')"),
    )

    op.create_table(
        "managed_mail_commands",
        sa.Column("service_identity_id", sa.BigInteger(), nullable=False),
        sa.Column("operation_id", sa.String(length=255), nullable=False),
        sa.Column("command_kind", sa.String(length=64), nullable=False),
        sa.Column("target_ref", sa.String(length=320), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("expected_revision", sa.Integer(), nullable=True),
        sa.Column("applied_revision", sa.Integer(), nullable=True),
        sa.Column("resource_id", sa.BigInteger(), nullable=True),
        sa.Column("claim_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_ref", sa.String(length=255), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="pending", nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending','completed','failed')", name="ck_managed_mail_command_status"),
        sa.CheckConstraint(
            "(status = 'pending' AND response_status IS NULL AND response_json IS NULL AND completed_at IS NULL) "
            "OR (status IN ('completed','failed') AND response_status IS NOT NULL "
            "AND response_json IS NOT NULL AND completed_at IS NOT NULL)",
            name="ck_managed_mail_command_result",
        ),
        sa.ForeignKeyConstraint(["claim_id"], ["address_claims.id"]),
        sa.ForeignKeyConstraint(["resource_id"], ["managed_mail_resources.id"]),
        sa.ForeignKeyConstraint(["service_identity_id"], ["platform_service_identities.id"]),
        sa.PrimaryKeyConstraint("service_identity_id", "operation_id"),
    )
    op.create_index("ix_managed_mail_command_identity_created", "managed_mail_commands", ["service_identity_id", "created_at"])
    op.create_index("ix_managed_mail_command_resource", "managed_mail_commands", ["resource_id", "created_at"])

    # Serialize the snapshot and retain deferred compatibility triggers so old
    # application versions remain safe throughout a rolling deployment.
    _lock_legacy_address_tables()
    _assert_legacy_addresses_are_ascii()
    _retire_empty_group_addresses_held_by_personal_owners()
    _assert_legacy_addresses_do_not_collide()
    _assert_mailbox_projection_ownership()
    _assert_tombstone_mailbox_addresses_match()
    _canonicalize_legacy_address_columns()
    bind = op.get_bind()
    user_address = _canonical_address_sql("email")
    alias_address = _canonical_address_sql("email")
    group_address = _canonical_address_sql("email")
    group_alias_address = _canonical_address_sql("email")
    row_id = _as_text_sql("id")
    alias_user_id = _as_text_sql("user_id")
    alias_group_id = _as_text_sql("group_id")
    bind.execute(
        sa.text(
            f"""
            INSERT INTO address_registry (
                normalized_address, state, address_kind, owner_kind, owner_ref, source_ref,
                revision, policy_version, created_at, updated_at
            )
            SELECT {user_address}, 'assigned', 'legacy', 'user_primary', {row_id}, {row_id},
                   1, 'legacy-v1', now(), now()
              FROM users
            UNION ALL
            SELECT {alias_address}, 'assigned', 'legacy', 'user_alias', {alias_user_id}, {row_id},
                   1, 'legacy-v1', now(), now()
              FROM user_email_aliases
            UNION ALL
            SELECT {group_address}, 'assigned', 'legacy', 'group_primary', {row_id}, {row_id},
                   1, 'legacy-v1', now(), now()
              FROM mail_groups
            UNION ALL
            SELECT {group_alias_address}, 'assigned', 'legacy', 'group_alias', {alias_group_id}, {row_id},
                   1, 'legacy-v1', now(), now()
              FROM mail_group_aliases
            """
        )
    )
    _install_legacy_registry_triggers()


def downgrade() -> None:
    bind = op.get_bind()
    counts = bind.execute(
        sa.text(
            """
            SELECT
                (SELECT count(*) FROM managed_mail_resources),
                (SELECT count(*) FROM address_claims),
                (SELECT count(*) FROM managed_mail_commands),
                (SELECT count(*) FROM platform_service_identities)
            """
        )
    ).one()
    if any(counts):
        raise RuntimeError("Refusing to drop durable managed-mail identities, claims, commands, or resources")
    _drop_legacy_registry_triggers()
    op.drop_index("ix_managed_mail_command_resource", table_name="managed_mail_commands")
    op.drop_index("ix_managed_mail_command_identity_created", table_name="managed_mail_commands")
    op.drop_table("managed_mail_commands")
    op.drop_index("uq_managed_mail_active_epoch", table_name="managed_mail_epochs")
    op.drop_index("ix_managed_mail_epoch_resource_state", table_name="managed_mail_epochs")
    op.drop_index("ix_managed_mail_epochs_resource_id", table_name="managed_mail_epochs")
    op.drop_table("managed_mail_epochs")
    op.drop_index("ix_managed_resource_identity_org", table_name="managed_mail_resources")
    op.drop_index("ix_managed_mail_resources_service_identity_id", table_name="managed_mail_resources")
    op.drop_table("managed_mail_resources")
    op.drop_index("ix_address_registry_reservation_expiry", table_name="address_registry")
    op.drop_index("ix_address_registry_owner", table_name="address_registry")
    op.drop_index("ix_address_registry_service_identity_id", table_name="address_registry")
    op.drop_index("ix_address_registry_claim_id", table_name="address_registry")
    op.drop_table("address_registry")
    op.drop_index("ix_address_claim_review_claim_created", table_name="address_claim_reviews")
    op.drop_index("ix_address_claim_reviews_claim_id", table_name="address_claim_reviews")
    op.drop_table("address_claim_reviews")
    op.drop_index("ix_address_claim_identity_org", table_name="address_claims")
    op.drop_index("ix_address_claim_address_created", table_name="address_claims")
    op.drop_index("ix_address_claims_service_identity_id", table_name="address_claims")
    op.drop_table("address_claims")
    op.drop_index("ix_platform_identity_active", table_name="platform_service_identities")
    op.drop_table("platform_service_identities")
