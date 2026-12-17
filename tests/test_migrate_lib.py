"""Unit tests for the migrate logic. A fake connection records SQL; no network."""
import sys
from pathlib import Path

import re

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import migrate_lib as m  # noqa: E402


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.log.append((" ".join(sql.split()), params))
        s = " ".join(sql.split())
        if "to_regclass('andon.schema_migrations')" in s:
            self._rows = [(self.conn.ledger_exists,)]
        elif s.startswith("SELECT version FROM andon.schema_migrations"):
            self._rows = [(v,) for v in sorted(self.conn.applied)]
        elif "FROM pg_roles WHERE rolname = 'app_schema_owner'" in s:
            self._rows = [(self.conn.owner_exists,)]
        elif s.startswith("SELECT rolname FROM pg_roles WHERE rolname = ANY"):
            self._rows = [(r,) for r in params[0] if r in self.conn.roles]
        elif s.startswith("INSERT INTO andon.schema_migrations"):
            self.conn.applied.add(params[0])
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self, applied=(), ledger_exists=True, owner_exists=True, roles=()):
        self.applied = set(applied)
        self.ledger_exists = ledger_exists
        self.owner_exists = owner_exists
        self.roles = set(roles)
        self.log = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def sqls(self):
        return [s for s, _ in self.log]


@pytest.fixture
def migdir(tmp_path):
    (tmp_path / "001_init.sql").write_text("CREATE SCHEMA a;")
    (tmp_path / "002_ack.sql").write_text("ALTER TABLE a;")
    (tmp_path / "README.md").write_text("ignored")
    return tmp_path


# ---- target validation -------------------------------------------------------

def test_dev_needs_no_confirmation():
    assert m.validate_target("dev", "") == "dev"


def test_production_refused_without_confirmation():
    with pytest.raises(m.TargetError, match="confirm_prod=yes"):
        m.validate_target("production", "")


@pytest.mark.parametrize("bad", ["no", "YES", "true", " yes"])
def test_production_refused_for_anything_but_exact_yes(bad):
    with pytest.raises(m.TargetError):
        m.validate_target("production", bad)


def test_production_allowed_with_exact_yes():
    assert m.validate_target("production", "yes") == "production"


@pytest.mark.parametrize("bad", ["", "Dev", "dev; drop", "a/b", "../production", "x" * 80])
def test_invalid_branch_ids_rejected(bad):
    with pytest.raises(m.TargetError):
        m.validate_target(bad, "yes")


def test_branch_resource_name():
    assert m.branch_resource("andon-live", "dev") == "projects/andon-live/branches/dev"


def test_assert_endpoint_matches_branch():
    m.assert_endpoint_on_branch("projects/andon-live/branches/dev/endpoints/primary", "andon-live", "dev")
    with pytest.raises(m.TargetError, match="does not belong"):
        m.assert_endpoint_on_branch(
            "projects/andon-live/branches/production/endpoints/primary", "andon-live", "dev"
        )


# ---- migration discovery -----------------------------------------------------

def test_list_migrations_sorted_and_filtered(migdir):
    got = m.list_migrations(migdir)
    assert [x.version for x in got] == ["001_init", "002_ack"]


def test_list_migrations_rejects_bad_names(tmp_path):
    (tmp_path / "init.sql").write_text("select 1")
    with pytest.raises(m.TargetError, match="NNN_name.sql"):
        m.list_migrations(tmp_path)


def test_list_migrations_rejects_duplicate_numbers(tmp_path):
    (tmp_path / "001_a.sql").write_text("select 1")
    (tmp_path / "001_b.sql").write_text("select 1")
    with pytest.raises(m.TargetError, match="duplicate"):
        m.list_migrations(tmp_path)


def test_list_migrations_empty_folder(tmp_path):
    assert m.list_migrations(tmp_path) == []


# ---- apply ------------------------------------------------------------------

def test_apply_runs_pending_in_order_and_records(migdir):
    conn = FakeConn(applied=(), ledger_exists=False)
    done = m.apply_pending(conn, m.list_migrations(migdir), log=lambda *_: None)
    assert done == ["001_init", "002_ack"]
    assert conn.applied == {"001_init", "002_ack"}
    sqls = conn.sqls()
    assert sqls.index("CREATE SCHEMA a;") < sqls.index("ALTER TABLE a;")


def test_apply_twice_is_a_noop(migdir):
    conn = FakeConn(applied=("001_init", "002_ack"))
    done = m.apply_pending(conn, m.list_migrations(migdir), log=lambda *_: None)
    assert done == []
    assert "CREATE SCHEMA a;" not in conn.sqls()
    assert "ALTER TABLE a;" not in conn.sqls()


def test_apply_skips_only_applied_versions(migdir):
    conn = FakeConn(applied=("001_init",))
    done = m.apply_pending(conn, m.list_migrations(migdir), log=lambda *_: None)
    assert done == ["002_ack"]


def test_apply_works_as_owner_role_once_it_exists(migdir):
    conn = FakeConn(applied=("001_init",), owner_exists=True)
    m.apply_pending(conn, m.list_migrations(migdir), log=lambda *_: None)
    assert "SET ROLE app_schema_owner" in conn.sqls()
    assert conn.sqls().index("SET ROLE app_schema_owner") < conn.sqls().index("ALTER TABLE a;")


def test_apply_does_not_set_role_before_owner_exists(tmp_path):
    (tmp_path / "001_init.sql").write_text("CREATE ROLE x;")
    conn = FakeConn(applied=(), ledger_exists=False, owner_exists=False)
    m.apply_pending(conn, m.list_migrations(tmp_path), log=lambda *_: None)
    assert "SET ROLE app_schema_owner" not in conn.sqls()


def test_failure_rolls_back_and_does_not_record(migdir):
    class Boom(FakeCursor):
        def execute(self, sql, params=None):
            if "ALTER TABLE a;" in sql:
                raise RuntimeError("boom")
            super().execute(sql, params)

    conn = FakeConn(applied=("001_init",))
    conn.cursor = lambda: Boom(conn)
    with pytest.raises(RuntimeError):
        m.apply_pending(conn, m.list_migrations(migdir), log=lambda *_: None)
    assert "002_ack" not in conn.applied
    assert conn.rollbacks >= 1


# ---- grants -----------------------------------------------------------------

UUID = "00000000-0000-0000-0000-0000000000bb"


def test_grants_only_to_roles_that_exist():
    conn = FakeConn(roles=(UUID,))
    granted = m.grant_app_roles(conn, [UUID, "11111111-1111-1111-1111-111111111111"], log=lambda *_: None)
    assert granted == [UUID]
    text = " ".join(conn.sqls())
    assert f'"{UUID}"' in text
    assert "11111111-1111" not in text


def test_grants_cover_tables_sequences_and_defaults():
    conn = FakeConn(roles=(UUID,))
    m.grant_app_roles(conn, [UUID], log=lambda *_: None)
    text = " ".join(conn.sqls())
    assert "GRANT USAGE ON SCHEMA andon" in text
    assert "GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA andon" in text
    assert "GRANT USAGE ON ALL SEQUENCES IN SCHEMA andon" in text
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE app_schema_owner IN SCHEMA andon" in text
    assert "REVOKE ALL ON andon.schema_migrations" in text  # then read-only: see test_ledger_is_read_only_for_the_app_role


def test_grants_never_include_delete_on_the_table():
    import re

    conn = FakeConn(roles=(UUID,))
    m.grant_app_roles(conn, [UUID], log=lambda *_: None)
    assert not re.search(r"GRANT[^;]*\bDELETE\b", " ".join(conn.sqls()))
    assert not re.search(r"GRANT[^;]*\b(ALL|TRUNCATE)\b[^;]*ON andon\.line_stops", " ".join(conn.sqls()))


def test_undo_goes_through_a_function_the_app_role_may_execute():
    conn = FakeConn(roles=(UUID,))
    m.grant_app_roles(conn, [UUID], log=lambda *_: None)
    sqls = conn.sqls()
    text = " ".join(sqls)
    assert any("CREATE OR REPLACE FUNCTION andon.withdraw_stop(p_stop_id bigint)" in q and "SECURITY DEFINER" in q for q in sqls)
    assert "REVOKE ALL ON FUNCTION andon.withdraw_stop(bigint) FROM PUBLIC" in text
    assert f'GRANT EXECUTE ON FUNCTION andon.withdraw_stop(bigint) TO "{UUID}"' in text
    # created once per run, as the owner role, before any grant
    assert sum("CREATE OR REPLACE FUNCTION" in q for q in sqls) == 1
    assert sqls.index("SET ROLE app_schema_owner") < next(i for i, q in enumerate(sqls) if "CREATE OR REPLACE FUNCTION" in q)


def test_withdraw_function_only_removes_a_fresh_open_unacknowledged_stop():
    body = " ".join(m.WITHDRAW_STOP_FUNCTION.split())
    for clause in ("l.status = 'OPEN'", "interval '30 seconds'", "to_jsonb(l) ->> 'acknowledged_at' IS NULL", "SET search_path = pg_catalog, andon"):
        assert clause in body


def test_ledger_is_read_only_for_the_app_role():
    conn = FakeConn(roles=(UUID,))
    m.grant_app_roles(conn, [UUID], log=lambda *_: None)
    sqls = conn.sqls()
    revoke = sqls.index(f'REVOKE ALL ON andon.schema_migrations FROM "{UUID}"')
    assert sqls[revoke + 1] == f'GRANT SELECT ON andon.schema_migrations TO "{UUID}"'


def test_no_function_is_created_when_no_role_is_present():
    conn = FakeConn(roles=())
    m.grant_app_roles(conn, [UUID], log=lambda *_: None)
    assert not any("CREATE OR REPLACE FUNCTION" in q for q in conn.sqls())


@pytest.mark.parametrize("bad", ['x"; DROP TABLE a; --', "a b", "", "role'name"])
def test_role_names_are_validated_before_quoting(bad):
    with pytest.raises(m.TargetError):
        m.grant_app_roles(FakeConn(roles=(bad,)), [bad], log=lambda *_: None)


def test_no_roles_means_no_grants():
    conn = FakeConn(roles=())
    assert m.grant_app_roles(conn, [UUID], log=lambda *_: None) == []


def test_synced_reads_are_select_only_and_only_for_roles_that_exist():
    conn = FakeConn(roles=(UUID,))
    granted = m.grant_synced_reads(conn, [UUID, "11111111-1111-1111-1111-111111111111"], log=lambda *_: None)
    assert granted == [UUID]
    text = " ".join(conn.sqls())
    assert f'GRANT USAGE ON SCHEMA andon_live TO "{UUID}"' in text
    assert f'GRANT SELECT ON andon_live.dim_station_synced TO "{UUID}"' in text
    assert f'GRANT SELECT ON andon_live.dim_reason_code_synced TO "{UUID}"' in text
    for word in ("INSERT", "UPDATE", "DELETE", "ALL", "11111111-1111"):
        assert word not in text
    assert conn.commits == 1


@pytest.mark.parametrize("bad", ['x"; DROP TABLE a; --', "a b", ""])
def test_synced_reads_validate_role_names(bad):
    with pytest.raises(m.TargetError):
        m.grant_synced_reads(FakeConn(roles=(bad,)), [bad], log=lambda *_: None)


# ---- which app roles each branch gets --------------------------------------

def test_production_only_ever_gets_the_prod_app():
    assert m.app_names_for_branch("production") == ["andon-live"]


@pytest.mark.parametrize("branch", ["dev", "feat-ack", "recover-1234", "fb-test"])
def test_every_other_branch_gets_only_the_dev_app(branch):
    assert m.app_names_for_branch(branch) == ["andon-live-dev"]


# ---- reset ------------------------------------------------------------------

def test_reset_runs_the_demo_only_file_and_commits():
    conn = FakeConn()
    m.run_reset(conn, "DELETE FROM x;", log=lambda *_: None)
    assert "DELETE FROM x;" in conn.sqls()
    assert conn.commits == 1


def test_undo_file_exists_and_is_outside_migrations():
    undo = ROOT / "scripts" / "reset" / "undo_002_ack.sql"
    assert undo.is_file()
    assert not list((ROOT / "migrations").glob("*undo*"))
    assert "DEMO ONLY" in undo.read_text()


def test_demo_undo_never_touches_the_withdraw_function_or_grants():
    text = (ROOT / "scripts" / "reset" / "undo_002_ack.sql").read_text()
    assert "withdraw_stop" not in text
    assert not re.search(r"DROP\s+(FUNCTION|SCHEMA|TABLE)", text, re.I)
    assert not re.search(r"\b(REVOKE|GRANT)\b", text, re.I)


def test_withdraw_function_does_not_depend_on_the_ack_column():
    """It must stay valid when undo 002 drops the column, so it reads it through to_jsonb."""
    assert "to_jsonb(l) ->> 'acknowledged_at'" in m.WITHDRAW_STOP_FUNCTION
    assert not re.search(r"l\.acknowledged_at", m.WITHDRAW_STOP_FUNCTION)


def test_migrations_folder_is_forward_only():
    """Numbered 001, 002, ... with no gaps, starting at 001_init. A new feature may add the next number."""
    names = sorted(p.name for p in (ROOT / "migrations").glob("*.sql"))
    assert names and names[0] == "001_init.sql"
    assert [int(n.split("_", 1)[0]) for n in names] == list(range(1, len(names) + 1))


def test_owner_membership_is_granted_with_set_option_when_role_exists():
    conn = FakeConn(roles={"sp-client-id"})
    assert m.grant_owner_membership(conn, "sp-client-id", log=lambda *_: None) is True
    assert any(s == 'GRANT app_schema_owner TO "sp-client-id" WITH SET TRUE, INHERIT TRUE' for s in conn.sqls())
    assert conn.commits == 1


def test_owner_membership_skipped_when_role_missing():
    conn = FakeConn(roles=set())
    assert m.grant_owner_membership(conn, "sp-client-id", log=lambda *_: None) is False
    assert not any(s.startswith("GRANT app_schema_owner") for s in conn.sqls())


@pytest.mark.parametrize("bad", ['x"; DROP ROLE a; --', "a b", "", "role'name"])
def test_owner_membership_rejects_unsafe_names(bad):
    with pytest.raises(m.TargetError):
        m.grant_owner_membership(FakeConn(), bad, log=lambda *_: None)


SP = "00000000-0000-0000-0000-000000000001"


def test_production_allowed_when_running_as_the_deployer():
    m.assert_runner_allowed("production", SP, SP)  # no exception


def test_runner_comparison_ignores_case_and_whitespace():
    m.assert_runner_allowed("production", f" {SP.upper()} ", SP)


def test_production_refused_for_a_person():
    with pytest.raises(m.TargetError, match="not the deployer"):
        m.assert_runner_allowed("production", "someone@example.com", SP)


@pytest.mark.parametrize("required", ["", "  ", None])
def test_production_refused_when_the_deployer_is_not_resolved(required):
    with pytest.raises(m.TargetError, match="could not be resolved"):
        m.assert_runner_allowed("production", SP, required)


@pytest.mark.parametrize("branch", ["dev", "feat-ack", "fb-test"])
def test_other_branches_are_not_restricted_by_runner(branch):
    m.assert_runner_allowed(branch, "someone@example.com", "")
    m.assert_runner_allowed(branch, "someone@example.com", SP)


class FakeSP:
    def __init__(self, name, app_id, active=True):
        self.display_name, self.application_id, self.active = name, app_id, active


class FakeSPApi:
    def __init__(self, sps=(), error=None):
        self.sps, self.error, self.filters = list(sps), error, []

    def list(self, filter=None):
        self.filters.append(filter)
        if self.error:
            raise self.error
        return iter(self.sps)


class FakeW:
    def __init__(self, **kw):
        self.service_principals = FakeSPApi(**kw)


def test_deployer_is_looked_up_by_name_and_returns_the_application_id():
    w = FakeW(sps=[FakeSP("andon-live-deployer", SP)])
    assert m.deployer_application_id(w) == SP
    assert w.service_principals.filters == ['displayName eq "andon-live-deployer"']


def test_lookup_ignores_similarly_named_and_inactive_service_principals():
    w = FakeW(sps=[
        FakeSP("andon-live-deployer-old", "11111111-1111-1111-1111-111111111111"),
        FakeSP("andon-live-deployer", "22222222-2222-2222-2222-222222222222", active=False),
        FakeSP("andon-live-deployer", SP),
    ])
    assert m.deployer_application_id(w) == SP


@pytest.mark.parametrize("sps", [[], [FakeSP("andon-live-deployer", SP), FakeSP("andon-live-deployer", "33333333-3333-3333-3333-333333333333")]])
def test_lookup_fails_closed_for_zero_or_many_matches(sps):
    with pytest.raises(m.TargetError, match="exactly one"):
        m.deployer_application_id(FakeW(sps=sps))


def test_lookup_fails_closed_when_the_api_errors():
    with pytest.raises(m.TargetError, match="Could not look up"):
        m.deployer_application_id(FakeW(error=RuntimeError("boom")))


def test_lookup_fails_closed_when_the_application_id_is_missing():
    with pytest.raises(m.TargetError, match="no application ID"):
        m.deployer_application_id(FakeW(sps=[FakeSP("andon-live-deployer", "")]))


def test_a_run_started_with_a_forged_parameter_is_still_refused():
    """The runner is compared with the id resolved in the workspace. A caller cannot supply their own."""
    resolved = m.deployer_application_id(FakeW(sps=[FakeSP("andon-live-deployer", SP)]))
    attacker = "someone@example.com"
    with pytest.raises(m.TargetError, match="not the deployer"):
        m.assert_runner_allowed("production", attacker, resolved)
