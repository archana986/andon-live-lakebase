"""Integration test: run the real migrate logic against a THROWAWAY Lakebase branch.

Skipped unless ANDON_IT_BRANCH names a branch (for example fb-wp4). It refuses
production, uses the caller's own Databricks login, and needs psycopg and
databricks-sdk. Create the branch first and delete it afterwards.

    ANDON_IT_BRANCH=fb-wp4 ANDON_IT_PROFILE=<profile> python -m pytest tests/integration -q
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))

BRANCH = os.environ.get("ANDON_IT_BRANCH")
pytestmark = pytest.mark.skipif(not BRANCH, reason="set ANDON_IT_BRANCH to a throwaway branch")

PROJECT = os.environ.get("ANDON_IT_PROJECT", "andon-live")


@pytest.fixture(scope="module")
def conn():
    from databricks.sdk import WorkspaceClient

    from andon_lakebase import lakebase_conn, migrate_lib

    assert BRANCH not in ("production", "dev"), "use a throwaway branch"
    migrate_lib.validate_target(BRANCH)
    w = WorkspaceClient(profile=os.environ.get("ANDON_IT_PROFILE"))
    ep = lakebase_conn.primary_endpoint(w, PROJECT, BRANCH)
    c = lakebase_conn.connect(w, ep)
    yield c
    c.close()


def _scalar(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def test_001_applies_then_is_a_noop(conn):
    from andon_lakebase import migrate_lib

    migs = migrate_lib.list_migrations(ROOT / "migrations")
    first = migrate_lib.apply_pending(conn, migs, log=lambda *_: None)
    second = migrate_lib.apply_pending(conn, migs, log=lambda *_: None)
    assert first in (["001_init"], [])  # [] if the branch already had it
    assert second == []
    assert _scalar(conn, "SELECT count(*) FROM andon.schema_migrations WHERE version = '001_init'") == 1


def test_objects_are_owned_by_the_owner_role(conn):
    owner = _scalar(
        conn,
        "SELECT tableowner FROM pg_tables WHERE schemaname='andon' AND tablename='line_stops'",
    )
    assert owner == "app_schema_owner"
    assert _scalar(conn, "SELECT nspowner::regrole::text FROM pg_namespace WHERE nspname='andon'") == "app_schema_owner"


def test_owner_role_cannot_log_in(conn):
    assert _scalar(conn, "SELECT rolcanlogin FROM pg_roles WHERE rolname='app_schema_owner'") is False


def test_replica_identity_is_full(conn):
    assert _scalar(conn, "SELECT relreplident::text FROM pg_class WHERE oid='andon.line_stops'::regclass") == "f"


def test_status_check_rejects_bad_values(conn):
    import psycopg

    with conn.cursor() as cur:
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("SET ROLE app_schema_owner")
            cur.execute("INSERT INTO andon.line_stops (station_id, reason_code, status) VALUES ('X','Y','BOGUS')")
    conn.rollback()


def test_002_applies_over_seeded_rows_with_not_valid_close_check(conn):
    """The branch is a child of dev, so it holds the seeded stops (closed, never acknowledged).

    A plain close-requires-ack CHECK would fail on them. The answer key adds it
    NOT VALID: existing rows are skipped, new and updated rows are still checked.
    The pair check stays plain and validated.
    """
    import psycopg

    from andon_lakebase import migrate_lib

    spike = ROOT.parent / "spike_artifacts" / "s6-app-genie-code-output" / "migrations" / "002_ack.sql"
    if not spike.is_file():
        pytest.skip("spike answer key not present")
    closed_before = _scalar(conn, "SELECT count(*) FROM andon.line_stops WHERE status = 'CLOSED'")
    assert closed_before > 0, "branch must hold seeded closed stops (create it as a child of dev)"

    # a plain constraint over the seeded rows fails (this is what NOT VALID avoids)
    with conn.cursor() as cur:
        cur.execute("SET ROLE app_schema_owner")
        cur.execute("ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz")
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "ALTER TABLE andon.line_stops ADD CONSTRAINT it_plain_chk "
                "CHECK (status <> 'CLOSED' OR acknowledged_at IS NOT NULL)"
            )
    conn.rollback()

    migs = [migrate_lib.Migration("002_ack", spike)]
    assert migrate_lib.apply_pending(conn, migs, log=lambda *_: None) == ["002_ack"]
    rows = {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT conname, convalidated FROM pg_constraint "
            "WHERE conrelid = 'andon.line_stops'::regclass AND contype = 'c'"
        )
        rows = dict(cur.fetchall())
    assert rows["line_stops_close_requires_ack_chk"] is False
    assert rows["line_stops_ack_pair_chk"] is True
    assert _scalar(conn, "SELECT count(*) FROM andon.line_stops WHERE status = 'CLOSED'") == closed_before

    # the rule is still enforced for new rows and for closing an open stop
    with conn.cursor() as cur:
        cur.execute("SET ROLE app_schema_owner")
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "INSERT INTO andon.line_stops (station_id, reason_code, status, closed_at) "
                "VALUES ('X', 'Y', 'CLOSED', now())"
            )
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute("SET ROLE app_schema_owner")
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "UPDATE andon.line_stops SET status = 'CLOSED', closed_at = now() "
                "WHERE stop_id = (SELECT min(stop_id) FROM andon.line_stops WHERE status = 'OPEN')"
            )
    conn.rollback()
    # acknowledging first lets the close through
    with conn.cursor() as cur:
        cur.execute("SET ROLE app_schema_owner")
        cur.execute(
            "UPDATE andon.line_stops SET acknowledged_by = 'Supervisor 1', acknowledged_at = now(), "
            "status = 'CLOSED', closed_at = now() "
            "WHERE stop_id = (SELECT min(stop_id) FROM andon.line_stops WHERE status = 'OPEN')"
        )
        assert cur.rowcount == 1
    conn.rollback()
    # leave the branch as it was for the next test
    migrate_lib.run_reset(conn, (ROOT / "scripts" / "reset" / "undo_002_ack.sql").read_text(), log=lambda *_: None)


def test_undo_script_removes_a_002_style_change(conn):
    from andon_lakebase import migrate_lib

    spike = ROOT.parent / "spike_artifacts" / "s6-app-genie-code-output" / "migrations" / "002_ack.sql"
    if not spike.is_file():
        pytest.skip("spike answer key not present")
    migrate_lib.run_reset(conn, (ROOT / "scripts" / "reset" / "undo_002_ack.sql").read_text(), log=lambda *_: None)
    migs = [migrate_lib.Migration("002_ack", spike)]
    assert migrate_lib.apply_pending(conn, migs, log=lambda *_: None) == ["002_ack"]
    cols = _scalar(conn, "SELECT count(*) FROM information_schema.columns WHERE table_schema='andon' AND table_name='line_stops' AND column_name LIKE 'acknowledged%'")
    assert cols == 2
    migrate_lib.run_reset(conn, (ROOT / "scripts" / "reset" / "undo_002_ack.sql").read_text(), log=lambda *_: None)
    cols = _scalar(conn, "SELECT count(*) FROM information_schema.columns WHERE table_schema='andon' AND table_name='line_stops' AND column_name LIKE 'acknowledged%'")
    assert cols == 0
    assert _scalar(conn, "SELECT count(*) FROM pg_constraint WHERE conrelid='andon.line_stops'::regclass AND contype='c' AND pg_get_constraintdef(oid) ILIKE '%acknowledged%'") == 0
    assert _scalar(conn, "SELECT count(*) FROM andon.schema_migrations WHERE version LIKE '002%'") == 0
    # and the undo is repeatable
    migrate_lib.run_reset(conn, (ROOT / "scripts" / "reset" / "undo_002_ack.sql").read_text(), log=lambda *_: None)


def test_grants_are_least_privilege_for_a_listed_role(conn):
    from andon_lakebase import migrate_lib

    role = "andon_it_role"
    with conn.cursor() as cur:
        cur.execute(
            f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') "
            f'THEN CREATE ROLE "{role}" NOLOGIN; END IF; END $$'
        )
    conn.commit()
    granted = migrate_lib.grant_app_roles(conn, [role, "andon_it_missing"], log=lambda *_: None)
    assert granted == [role]

    def can(priv, table):
        return _scalar(conn, "SELECT has_table_privilege(%s, %s, %s)", (role, table, priv))

    assert can("SELECT", "andon.line_stops") and can("INSERT", "andon.line_stops") and can("UPDATE", "andon.line_stops")
    assert not can("DELETE", "andon.line_stops")
    # the ledger is read-only for the app (the status bar reads the latest version)
    assert can("SELECT", "andon.schema_migrations")
    assert not can("INSERT", "andon.schema_migrations")
    assert not can("UPDATE", "andon.schema_migrations")
    assert not can("DELETE", "andon.schema_migrations")
    # undo goes through the narrow function only
    assert _scalar(conn, "SELECT has_function_privilege(%s, 'andon.withdraw_stop(bigint)', 'EXECUTE')", (role,))
    assert not _scalar(conn, "SELECT has_function_privilege('public', 'andon.withdraw_stop(bigint)', 'EXECUTE')")
    # A table created later by the owner (a future migration) is covered by default privileges.
    with conn.cursor() as cur:
        cur.execute("SET ROLE app_schema_owner")
        cur.execute("DROP TABLE IF EXISTS andon.it_future")
        cur.execute("CREATE TABLE andon.it_future (id int)")
        cur.execute("RESET ROLE")
    conn.commit()
    assert can("SELECT", "andon.it_future") and not can("DELETE", "andon.it_future")


def test_withdraw_stop_survives_the_demo_undo_and_still_works(conn):
    """The demo reset (undo 002) must keep andon.withdraw_stop, and it must work with
    and without the acknowledged_at column (that is why it reads it through to_jsonb)."""
    from andon_lakebase import migrate_lib

    undo_sql = (ROOT / "scripts" / "reset" / "undo_002_ack.sql").read_text()
    role = "andon_it_role"
    migrate_lib.grant_app_roles(conn, [role], log=lambda *_: None)

    def fn_exists():
        return _scalar(conn, "SELECT count(*) FROM pg_proc WHERE proname = 'withdraw_stop' AND pronamespace = 'andon'::regnamespace")

    def raise_and_withdraw(age_seconds):
        with conn.cursor() as cur:
            cur.execute("SET ROLE app_schema_owner")
            cur.execute(
                "INSERT INTO andon.line_stops (station_id, reason_code, status, raised_at) "
                "VALUES ('IT-WD', 'IT', 'OPEN', now() - make_interval(secs => %s)) RETURNING stop_id",
                (age_seconds,),
            )
            stop_id = cur.fetchone()[0]
            cur.execute("RESET ROLE")
        conn.commit()
        return stop_id, _scalar(conn, "SELECT andon.withdraw_stop(%s)", (stop_id,))

    try:
        assert fn_exists() == 1
        stop_id, withdrawn = raise_and_withdraw(5)
        assert withdrawn is True  # young, open, unacknowledged
        stop_id, withdrawn = raise_and_withdraw(120)
        assert withdrawn is False  # too old: stays
        # run the undo (002 is not applied here, so it is a no-op) and check again
        migrate_lib.run_reset(conn, undo_sql, log=lambda *_: None)
        assert fn_exists() == 1
        assert _scalar(conn, "SELECT has_function_privilege(%s, 'andon.withdraw_stop(bigint)', 'EXECUTE')", (role,))
        _, withdrawn = raise_and_withdraw(5)
        assert withdrawn is True
        # with 002 applied (the column exists) an acknowledged stop is refused, then undo again
        spike = ROOT.parent / "spike_artifacts" / "s6-app-genie-code-output" / "migrations" / "002_ack.sql"
        if spike.is_file():
            assert migrate_lib.apply_pending(conn, [migrate_lib.Migration("002_ack", spike)], log=lambda *_: None) == ["002_ack"]
            with conn.cursor() as cur:
                cur.execute("SET ROLE app_schema_owner")
                cur.execute(
                    "INSERT INTO andon.line_stops (station_id, reason_code, status, acknowledged_by, acknowledged_at) "
                    "VALUES ('IT-WD', 'IT', 'OPEN', 'Supervisor 1', now()) RETURNING stop_id"
                )
                acked_id = cur.fetchone()[0]
                cur.execute("RESET ROLE")
            conn.commit()
            assert _scalar(conn, "SELECT andon.withdraw_stop(%s)", (acked_id,)) is False
            _, withdrawn = raise_and_withdraw(5)
            assert withdrawn is True
            migrate_lib.run_reset(conn, undo_sql, log=lambda *_: None)
            assert fn_exists() == 1
            _, withdrawn = raise_and_withdraw(5)
            assert withdrawn is True
    finally:
        with conn.cursor() as cur:
            cur.execute("SET ROLE app_schema_owner")
            cur.execute("DELETE FROM andon.line_stops WHERE station_id = 'IT-WD'")
            cur.execute("RESET ROLE")
        conn.commit()
