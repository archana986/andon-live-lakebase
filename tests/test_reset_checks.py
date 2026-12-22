"""Reset, branch view, CI, and setup checks. Fakes only: no network, no workspace.

Arrange-Act-Assert. Each rule has a happy path, an edge case and a failure path.
"""
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "app"))

from andon_lakebase import ci_lib, reset_lib as r  # noqa: E402
import branches as bv  # noqa: E402
import app as andon_app  # noqa: E402
import db  # noqa: E402


def _load_reset_demo():
    spec = importlib.util.spec_from_file_location("reset_demo", ROOT / "scripts" / "reset_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses looks the module up by name while it is being built
    spec.loader.exec_module(mod)
    return mod


# ---- F1: feature branches (GitHub and local) ---------------------------------

@pytest.mark.parametrize("name", ["feat-ack", "feat-ack-2", "feat-x9"])
def test_feature_branch_names_are_deletable_in_git(name):
    assert r.is_feature_branch(name)


@pytest.mark.parametrize("name", ["main", "dev", "production", "feat-", "feat_ack", "feat-Ack", "feature-x", "fallback/002-ack", ""])
def test_everything_else_is_never_a_feature_branch_to_delete(name):
    assert not r.is_feature_branch(name)


def test_demo_feature_branches_keeps_only_feature_names_and_sorts():
    names = ["main", "feat-ack-2", "fallback/002-ack", "feat-ack", "dev", "feat_bad"]
    assert r.demo_feature_branches(names) == ["feat-ack", "feat-ack-2"]


def test_assert_feature_branch_refuses_main():
    with pytest.raises(r.ResetError):
        r.assert_feature_branch("main")


def test_feature_message_is_ok_when_the_git_folder_equals_main():
    assert r.feature_branch_message("feat-ack", True, "a2f17f4" + "0" * 33, "a2f17f4" + "0" * 33) == "OK: feat-ack = main (a2f17f4)"


def test_feature_message_stops_when_the_branch_is_at_another_commit():
    msg = r.feature_branch_message("feat-ack", True, "99f42a4" + "1" * 33, "a2f17f4" + "0" * 33)
    assert msg.startswith("STOP: feat-ack is at 99f42a4, main is at a2f17f4")
    assert "delete the branch and create it again" in msg


def test_feature_message_stops_when_the_branch_is_not_checked_out():
    msg = r.feature_branch_message("feat-ack", False, None, "a2f17f4" + "0" * 33)
    assert msg.startswith("STOP: feat-ack is not checked out")


# ---- B2: the app must run code from after the last bundle deploy -------------

T0 = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)


def test_promotion_is_ok_when_the_app_is_newer_than_the_bundle():
    ok, msg = r.promotion_message("andon-live-dev", T0 + timedelta(minutes=5), T0)
    assert ok and msg.startswith("OK: andon-live-dev")


def test_promotion_stops_when_the_app_predates_the_last_bundle_deploy():
    ok, msg = r.promotion_message("andon-live", T0, T0 + timedelta(minutes=5))
    assert not ok
    assert msg == "STOP: andon-live runs code from before the last bundle deploy; open the app and click Deploy"


def test_promotion_is_unknown_when_a_time_is_missing():
    ok, msg = r.promotion_message("andon-live-dev", None, T0)
    assert not ok and msg.startswith("UNKNOWN")


def test_promotion_check_reads_both_times_from_the_sdk():
    mod = _load_reset_demo()
    app_time = (T0 + timedelta(minutes=9)).isoformat().replace("+00:00", "Z")

    class Deploy:
        create_time = app_time

    class App:
        active_deployment = Deploy()

    class Apps:
        def get(self, name):
            return App()

    class Ws:
        def get_status(self, path):
            assert path.endswith("/.bundle/andon-live/dev/state/resources.json")
            return type("S", (), {"modified_at": int(T0.timestamp() * 1000)})()

    ctx = type("C", (), {"me": "someone@example.com", "w": type("W", (), {"apps": Apps(), "workspace": Ws()})()})()
    ok, msg = mod.check_promotion(ctx, "dev")
    assert ok and "after the last bundle deploy" in msg


def test_as_utc_accepts_iso_strings_epoch_millis_and_none():
    mod = _load_reset_demo()
    assert mod._as_utc("2026-12-16T15:00:00Z") == T0
    assert mod._as_utc(int(T0.timestamp() * 1000)) == T0
    assert mod._as_utc(None) is None


# ---- B5: database checks retry with a new connection --------------------------

def test_with_retries_returns_on_the_second_try_and_waits_between():
    calls, waits = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 2:
            raise ConnectionError("dropped")
        return "fine"

    assert r.with_retries(flaky, attempts=3, sleep=waits.append, log=lambda *_: None) == "fine"
    assert len(calls) == 2 and waits == [2.0]


def test_with_retries_raises_the_real_error_after_the_last_attempt():
    calls = []

    def always():
        calls.append(1)
        raise ConnectionError("still down")

    with pytest.raises(ConnectionError, match="still down"):
        r.with_retries(always, attempts=3, sleep=lambda s: None, log=lambda *_: None)
    assert len(calls) == 3


def test_with_retries_never_retries_a_refusal():
    calls = []

    def refuse():
        calls.append(1)
        raise r.ResetError("production is refused")

    with pytest.raises(r.ResetError):
        r.with_retries(refuse, attempts=3, sleep=lambda s: None, log=lambda *_: None)
    assert calls == [1]


def test_with_retries_rejects_zero_attempts():
    with pytest.raises(ValueError):
        r.with_retries(lambda: None, attempts=0)


# ---- F3: the CI branch helpers ---------------------------------------------------

def test_ci_branch_name_is_ci_pr_and_the_number():
    assert ci_lib.ci_branch_name(12) == "ci-pr-12"


@pytest.mark.parametrize("bad", [0, -1, "12", True, None])
def test_ci_branch_name_refuses_anything_that_is_not_a_positive_number(bad):
    with pytest.raises(ValueError):
        ci_lib.ci_branch_name(bad)


@pytest.mark.parametrize("name", ["ci-pr-12", "ci-pr-1"])
def test_assert_ci_branch_accepts_only_ci_pr_names(name):
    assert ci_lib.assert_ci_branch(name) == name


@pytest.mark.parametrize("name", ["dev", "production", "main", "ci-pr-0", "ci-pr-12x", "feat-ack", "ci-pr-", ""])
def test_assert_ci_branch_refuses_everything_else(name):
    with pytest.raises(ValueError):
        ci_lib.assert_ci_branch(name)


def test_columns_added_lists_only_new_columns_sorted():
    dev = {("line_stops", "stop_id"), ("line_stops", "status")}
    branch = dev | {("line_stops", "acknowledged_at"), ("line_stops", "acknowledged_by")}
    assert ci_lib.columns_added(dev, branch) == ["line_stops.acknowledged_at", "line_stops.acknowledged_by"]


def test_comment_body_has_the_marker_and_the_results():
    body = ci_lib.comment_body(branch="ci-pr-7", migrations_applied=["002_ack"], columns_added_list=["line_stops.acknowledged_at"],
                               test_passed=False, test_summary="1 failed")
    assert body.startswith(ci_lib.COMMENT_MARKER)
    assert "`ci-pr-7`" in body and "002_ack" in body and "`line_stops.acknowledged_at`" in body
    assert "FAILED" in body and "1 failed" in body
    assert "dev" in body and "production" in body  # states what it does not touch


def test_comment_body_refuses_a_non_ci_branch():
    with pytest.raises(ValueError):
        ci_lib.comment_body(branch="dev", migrations_applied=[], columns_added_list=[], test_passed=True, test_summary="")


def test_pr_workflow_skips_on_forks_and_deletes_on_close():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "pr-dry-run.yml").read_text())
    on = wf.get("on") or wf.get(True)  # PyYAML reads the bare key `on` as the boolean True
    assert on["pull_request"]["types"] == ["opened", "synchronize", "reopened", "closed"]
    assert wf["jobs"]["dry-run"]["if"] == "github.event.action != 'closed'"
    assert wf["jobs"]["cleanup"]["if"] == "github.event.action == 'closed'"
    text = (ROOT / ".github" / "workflows" / "pr-dry-run.yml").read_text()
    assert "CI secrets are not set" in text and "scripts/scan_private.sh" in text
    assert "pr_dry_run.py delete" in text and "pr_dry_run.py run" in text


def test_pr_workflow_keeps_secret_values_out_of_the_file():
    text = (ROOT / ".github" / "workflows" / "pr-dry-run.yml").read_text()
    assert not re.search(r"dapi[0-9a-f]{8,}|client_secret:\s*[^$\s]", text)
    assert text.count("${{ secrets.DATABRICKS_CLIENT_SECRET }}") >= 2


# ---- F2: the branch view (pure functions and the endpoint) -----------------------

COLS = [
    ("line_stops", "stop_id", "bigint", True),
    ("line_stops", "status", "text", True),
]
CONS = [("line_stops", "line_stops_pkey", "p")]


def test_build_snapshot_formats_columns_and_constraints():
    snap = bv.build_snapshot(COLS, CONS)
    assert snap == {"columns": ["line_stops.status text NOT NULL", "line_stops.stop_id bigint NOT NULL"],
                    "constraints": ["line_stops.line_stops_pkey (primary key)"]}


def test_schema_diff_reports_what_the_bound_branch_adds():
    parent = bv.build_snapshot(COLS, CONS)
    bound = bv.build_snapshot(COLS + [("line_stops", "acknowledged_at", "timestamp with time zone", False)],
                              CONS + [("line_stops", "line_stops_close_requires_ack_chk", "c")])
    diff = bv.schema_diff(parent, bound)
    assert diff["columns_added"] == ["line_stops.acknowledged_at timestamp with time zone"]
    assert diff["constraints_added"] == ["line_stops.line_stops_close_requires_ack_chk (check)"]
    assert diff["columns_removed"] == [] and diff["constraints_removed"] == []


def test_schema_diff_of_identical_branches_is_empty():
    snap = bv.build_snapshot(COLS, CONS)
    assert all(v == [] for v in bv.schema_diff(snap, snap).values())


class _Cur:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.sql.append(" ".join(sql.split()))
        self.rows = self.conn.answer(" ".join(sql.split()))

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _Conn:
    def __init__(self, answer):
        self.sql, self._answer, self.rolled_back = [], answer, False

    def close(self):
        self.closed = True

    def cursor(self):
        return _Cur(self)

    def answer(self, sql):
        return self._answer(sql)

    def rollback(self):
        self.rolled_back = True


def test_read_snapshot_is_read_only_and_rolls_back_and_accepts_dict_rows():
    def answer(sql):
        if "pg_attribute" in sql:
            return [{"table_name": "line_stops", "column_name": "status", "data_type": "text", "not_null": True}]
        return [{"table_name": "line_stops", "constraint_name": "k", "kind": "c"}]

    conn = _Conn(answer)
    snap = bv.read_snapshot(conn)
    assert snap["columns"] == ["line_stops.status text NOT NULL"]
    assert snap["constraints"] == ["line_stops.k (check)"]
    assert conn.sql[0] == bv.READ_ONLY and conn.rolled_back
    joined = " ".join(conn.sql).upper()
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|GRANT|ALTER|CREATE)\b", joined)


def test_applied_version_is_none_when_the_ledger_is_empty():
    assert bv.applied_version(_Conn(lambda sql: [])) is None


def test_applied_version_reads_the_newest_version():
    assert bv.applied_version(_Conn(lambda sql: [{"version": "002_ack"}])) == "002_ack"


@pytest.fixture
def branch_client(monkeypatch):
    monkeypatch.setenv("LAKEBASE_ENDPOINT", "projects/andon-live/branches/dev/endpoints/primary")
    holder = {}

    def make(answer, parent=None, parent_error=None, connect_error=None, parent_answer=None):
        conn = _Conn(answer)
        andon_app.app.dependency_overrides[andon_app.get_conn] = lambda: conn

        def parent_of(resource):
            if parent_error:
                raise parent_error
            return parent

        def connect_branch(resource):
            if connect_error:
                raise connect_error
            pc = _Conn(parent_answer or (lambda sql: []))
            return pc

        monkeypatch.setattr(db, "parent_of", parent_of)
        monkeypatch.setattr(db, "connect_branch", connect_branch)
        holder["conn"] = conn
        return TestClient(andon_app.app)

    yield make
    andon_app.app.dependency_overrides.clear()


def _schema_answer(extra_column=False):
    def answer(sql):
        if "schema_migrations" in sql:
            return [{"version": "001_init"}]
        if "pg_attribute" in sql:
            rows = [{"table_name": "line_stops", "column_name": "stop_id", "data_type": "bigint", "not_null": True}]
            if extra_column:
                rows.append({"table_name": "line_stops", "column_name": "acknowledged_at", "data_type": "timestamp", "not_null": False})
            return rows
        return []
    return answer


def test_branches_api_shows_the_diff_against_the_parent(branch_client, monkeypatch):
    parent_answer = _schema_answer(extra_column=False)
    client = branch_client(_schema_answer(extra_column=True), parent="projects/andon-live/branches/production", parent_answer=parent_answer)
    body = client.get("/api/branches").json()
    assert body["branch"] == "dev" and body["parent"] == "production"
    assert body["applied_version"] == "001_init"
    assert body["diff"]["columns_added"] == ["line_stops.acknowledged_at timestamp"]
    assert body["diff_error"] is None and body["parent_error"] is None


def test_branches_api_explains_when_the_parent_cannot_be_read(branch_client):
    client = branch_client(_schema_answer(), parent="projects/andon-live/branches/production",
                           connect_error=PermissionError("no CONNECT on production"))
    body = client.get("/api/branches").json()
    assert body["diff"] is None
    assert body["diff_error"] == "Comparison not available (this app cannot read production)."


def test_branches_api_explains_when_the_parent_is_unknown(branch_client):
    client = branch_client(_schema_answer(), parent_error=PermissionError("denied"))
    body = client.get("/api/branches").json()
    assert body["parent"] is None and body["parent_error"].startswith("PermissionError")
    assert body["diff"] is None


def test_branches_page_is_served_and_names_itself_and_links_from_the_shell(branch_client):
    client = branch_client(_schema_answer(), parent=None)
    r_ = client.get("/branches")
    assert r_.status_code == 200 and 'data-page="branches"' in r_.text
    shell = (ROOT / "app" / "static" / "shell.js").read_text()
    assert '<a href="/branches"' in shell


def test_branches_page_has_no_write_calls():
    html = (ROOT / "app" / "static" / "branches.html").read_text()
    assert 'method: "POST"' not in html and 'method: "DELETE"' not in html and 'method: "PATCH"' not in html


# ---- F6: the synthetic source-data notebook --------------------------------------

NB_PATH = ROOT / "notebooks" / "00_create_source_data.ipynb"


def _nb():
    return json.loads(NB_PATH.read_text())


def _code(nb):
    return "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")


def test_source_notebook_starts_with_a_markdown_title():
    cells = _nb()["cells"]
    assert cells[0]["cell_type"] == "markdown" and "".join(cells[0]["source"]).startswith("# ")


def test_source_notebook_puts_markdown_before_every_code_cell():
    cells = _nb()["cells"]
    for i, c in enumerate(cells):
        if c["cell_type"] == "code":
            assert i > 0 and cells[i - 1]["cell_type"] == "markdown"


def test_source_notebook_has_no_horizontal_rules_in_markdown():
    for c in _nb()["cells"]:
        if c["cell_type"] == "markdown":
            assert "---" not in "".join(c["source"])


def test_source_notebook_never_sets_spark_conf_and_has_no_private_names():
    src = _code(_nb())
    assert "spark.conf.set" not in src
    private = "ak" + "rishn|" + "arch" + "ana|@data" + "bricks"  # split so this file does not hold the literal
    assert not re.search(private, "".join("".join(c["source"]) for c in _nb()["cells"]), re.I)


def test_source_notebook_catalog_has_no_default_and_refuses_empty():
    src = _code(_nb())
    assert 'dbutils.widgets.text("catalog", "")' in src
    assert "There is no default" in src


def test_source_notebook_refuses_to_overwrite_unless_asked():
    src = _code(_nb())
    assert 'dbutils.widgets.text("overwrite", "no")' in src
    assert 'if existing and OVERWRITE != "yes"' in src
    assert "CREATE TABLE IF NOT EXISTS" in src and "CREATE SCHEMA IF NOT EXISTS" in src


def test_source_data_has_the_seed_codes_and_the_row_counts():
    from andon_lakebase import synth_data

    text = "\n".join("".join(c["source"]) for c in _nb()["cells"] if c["cell_type"] == "code")
    assert "from andon_lakebase.synth_data import" in text
    all_codes = set(synth_data.station_ids()) | set(synth_data.reason_codes())
    for code in ["BS-01", "BS-04", "GA-03", "MECH-JAM", "MECH-ROBOT", "MECH-TOOL", "MAT-STARVE", "MAT-WRONG", "QUAL-HOLD"]:
        assert code in all_codes, code
    assert len(synth_data.STATIONS) == 8 and len(set(synth_data.station_ids())) == 8
    assert len(synth_data.EVENTS) == 21


def test_source_data_job_is_in_the_bundle_and_points_at_the_notebook():
    jobs = (ROOT / "resources" / "jobs.yml").read_text()
    assert "create-source-data:" in jobs
    assert "notebook_path: ../notebooks/00_create_source_data.ipynb" in jobs
    assert "default: ${var.catalog}" in jobs
    assert (ROOT / "notebooks" / "00_create_source_data.ipynb").is_file()


def test_seed_job_passes_the_catalog_and_the_seed_refuses_an_empty_one():
    jobs = (ROOT / "resources" / "jobs.yml").read_text()
    seed_block = jobs.split("          name: andon-live-seed-dev")[1].split("tasks:")[0]
    assert "name: catalog" in seed_block and "default: ${var.catalog}" in seed_block
    seed = json.loads((ROOT / "notebooks" / "seed.ipynb").read_text())
    src = "\n".join("".join(c["source"]) for c in seed["cells"] if c["cell_type"] == "code")
    assert 'dbutils.widgets.text("catalog", "")' in src
    assert "There is no default" in src


def test_bundle_has_no_default_catalog():
    bundle = yaml.safe_load((ROOT / "databricks.yml").read_text())
    assert "default" not in bundle["variables"]["catalog"]
    assert "--var catalog=" in bundle["variables"]["catalog"]["description"]


# ---- the scrub and the private-value scanner ---------------------------------

def test_scanner_is_clean_on_the_repo():
    proc = subprocess.run([str(ROOT / "scripts" / "scan_private.sh")], cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_scanner_fires_on_a_known_bad_value(tmp_path):
    # A throwaway repo: one tracked file with a fake-looking but flagged value. Built in tmp, nothing in the repo.
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "scan_private.sh").write_text((ROOT / "scripts" / "scan_private.sh").read_text())
    (repo / "scripts" / "scan_private.sh").chmod(stat.S_IRWXU)
    (repo / "notes.md").write_text("host: ad" + "b-12345678" + "90123456\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    proc = subprocess.run([str(repo / "scripts" / "scan_private.sh")], cwd=repo, capture_output=True, text=True)
    assert proc.returncode == 1 and "notes.md:1" in proc.stdout


def test_publicignore_keeps_the_private_folder_out_of_the_export():
    lines = [l.strip() for l in (ROOT / ".publicignore").read_text().splitlines() if l.strip() and not l.startswith("#")]
    assert "private/" in lines


def test_private_evidence_is_not_in_the_public_tree():
    assert not (ROOT / "evidence").exists()
    if not (ROOT / "private").is_dir():
        pytest.skip("private/ is excluded from the public export")
    assert (ROOT / "private" / "evidence").is_dir()


# ---- F7: the one setup path -------------------------------------------------------

SETUP = ROOT / "scripts" / "setup.sh"


def _setup(args, env=None):
    return subprocess.run(["bash", str(SETUP), *args], capture_output=True, text=True, env=env or dict(os.environ))


def test_setup_dry_run_lists_the_steps_in_order_and_changes_nothing():
    r_ = _setup(["-p", "p", "--catalog", "c", "--dry-run"])
    assert r_.returncode == 0, r_.stderr
    lines = [l for l in r_.stdout.splitlines() if l.startswith("[dry-run]")]
    assert len(lines) == 13
    assert "source data" in lines[2] and "bundle deploy -t prod" in lines[3]
    assert "database andon" in lines[4] and "owner role" in lines[5]
    assert "bundle deploy -t prod again" in lines[6] and "bundle deploy -t dev" in lines[7]
    assert r_.stdout.strip().endswith("Nothing was changed.")


def test_setup_requires_a_profile_and_a_catalog():
    assert _setup(["--catalog", "c"]).returncode == 2
    assert _setup(["-p", "p"]).returncode == 2


@pytest.mark.parametrize("bad", ["my-catalog", "cat alog", "cat;drop"])
def test_setup_refuses_a_catalog_with_odd_characters(bad):
    r_ = _setup(["-p", "p", "--catalog", bad])
    assert r_.returncode == 2 and "letters, digits and underscores" in r_.stderr


def test_setup_stops_with_the_login_command_when_the_cli_cannot_authenticate(tmp_path):
    shim = tmp_path / "databricks"
    shim.write_text("#!/usr/bin/env bash\nexit 1\n")
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    r_ = _setup(["-p", "fe", "--catalog", "c"], env)
    assert r_.returncode == 2
    assert "Log in first: databricks auth login --profile fe" in r_.stderr


def test_setup_stops_with_a_click_path_when_the_deployer_does_not_exist(tmp_path):
    shim = tmp_path / "databricks"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ \"$1\" = \"current-user\" ]; then echo \'{\"userName\": \"someone@example.com\"}\'; exit 0; fi\n'
        'if [ \"$1\" = \"service-principals\" ]; then echo \'[]\'; exit 0; fi\n'
        "exit 0\n"
    )
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    r_ = _setup(["-p", "p", "--catalog", "c"], env)
    assert r_.returncode == 3
    assert "service-principals create --display-name andon-live-deployer" in r_.stderr
    assert "Use permission" in r_.stderr


def test_setup_owner_role_step_prints_the_grant_and_waits_for_a_person(tmp_path):
    # Only the human-owned step is checked here: the script must stop before any prod deploy without the flag.
    shim = tmp_path / "databricks"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ \"$1\" = \"current-user\" ]; then echo \'{\"userName\": \"someone@example.com\"}\'; exit 0; fi\n'
        'if [ \"$1\" = \"service-principals\" ]; then echo \'[{\"displayName\": \"andon-live-deployer\", \"applicationId\": \"00000000-0000-0000-0000-0000000000dd\"}]\'; exit 0; fi\n'
        'if [ \"$1\" = \"workspace\" ]; then exit 0; fi\n'
        'if [ \"$1\" = \"jobs\" ]; then echo \'{\"state\": {\"result_state\": \"SUCCESS\"}}\'; exit 0; fi\n'
        'if [ \"$1\" = \"bundle\" ]; then exit 0; fi\n'
        'if [ \"$1\" = \"postgres\" ]; then echo \'{\"databases\": [{\"name\": \"projects/andon-live/branches/production/databases/andon\"}]}\'; exit 0; fi\n'
        "exit 0\n"
    )
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    r_ = _setup(["-p", "p", "--catalog", "c"], env)
    assert r_.returncode == 3
    assert 'GRANT app_schema_owner TO "00000000-0000-0000-0000-0000000000dd" WITH SET TRUE, INHERIT TRUE;' in r_.stderr
    assert "--owner-role-ready" in r_.stderr


def test_setup_stops_with_the_create_database_command_when_andon_is_missing(tmp_path):
    shim = tmp_path / "databricks"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ \"$1\" = \"current-user\" ]; then echo \'{\"userName\": \"someone@example.com\"}\'; exit 0; fi\n'
        'if [ \"$1\" = \"service-principals\" ]; then echo \'[{\"displayName\": \"andon-live-deployer\", \"applicationId\": \"00000000-0000-0000-0000-0000000000dd\"}]\'; exit 0; fi\n'
        'if [ \"$1\" = \"workspace\" ]; then exit 0; fi\n'
        'if [ \"$1\" = \"jobs\" ]; then echo \'{\"state\": {\"result_state\": \"SUCCESS\"}}\'; exit 0; fi\n'
        'if [ \"$1\" = \"bundle\" ]; then exit 0; fi\n'
        'if [ \"$1\" = \"postgres\" ]; then echo \'{\"databases\": []}\'; exit 0; fi\n'
        "exit 0\n"
    )
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    r_ = _setup(["-p", "p", "--catalog", "c"], env)
    assert r_.returncode == 3
    assert "create-database projects/andon-live/branches/production --database-id andon" in r_.stderr
    assert "--owner-role-ready" not in r_.stderr  # the owner step is not reached


def test_setup_script_finishes_production_before_it_deploys_dev():
    # dev is a copy of production taken when it is created, so production must be complete first.
    text = SETUP.read_text()
    order = [text.index(s) for s in ('step "3 source data', 'step "4 bundle deploy -t prod', 'step "5 database andon',
                                     'step "6 owner role', 'step "7 bundle deploy -t prod again',
                                     'step "8 bundle deploy -t dev')]
    assert order == sorted(order)
    assert "--owner-role-ready" in text and "reset_demo.py --check" in text


# ---- docs: the limits and the branch rules are written down -----------------------

def test_setup_doc_states_the_branch_limits_and_the_missed_deploy_rule():
    t = (ROOT / "docs" / "SETUP.md").read_text()
    for needle in ["500 branches", "20 computes", "1 protected branch", "2 to 30 days", "click Deploy", "Cmd+Shift+R",
                   "scripts/setup.sh", "Log in first"]:
        assert needle in t, needle
    assert "10 active branches" not in t


def test_readme_has_the_architecture_image_and_the_run_section():
    t = (ROOT / "README.md").read_text()
    assert "docs/images/architecture.png" in t and "## Run it yourself" in t
    assert (ROOT / "docs" / "images" / "architecture.png").is_file()
    assert "scripts/setup.sh" in t
    for needle in ["## One change", "--catalog <catalog>", "feat-ack", "pr-dry-run.yml", "002_ack.sql"]:
        assert needle in t, needle


# ---- the bundle needs the catalog, because databricks.yml has no default ----------

def test_reset_refuses_to_run_a_bundle_command_without_the_catalog(monkeypatch):
    rd = _load_reset_demo()
    monkeypatch.delenv("BUNDLE_VAR_catalog", raising=False)
    ctx = rd.Ctx.__new__(rd.Ctx)  # no workspace call: only the guard is under test
    ctx.profile = "p"
    with pytest.raises(SystemExit) as err:
        ctx.bundle("validate", "-t", "dev")
    assert "BUNDLE_VAR_catalog" in str(err.value)


# ---- step order: local main is fast-forwarded before the 002 revert check ------------------------

def _load_reset_demo_for_order():
    name = "reset_demo_order"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "reset_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _git_as(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _pr_merged_on_origin(tmp_path):
    """A bare origin whose main has the merge that adds 002, and a local clone still at the base commit."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    local = tmp_path / "local"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    (work / "app.py").write_text("v1\n")
    _git_as(work, "add", "-A")
    _git_as(work, "commit", "-qm", "base")
    _git_as(work, "remote", "add", "origin", str(origin))
    _git_as(work, "push", "-q", "origin", "main")
    subprocess.run(["git", "clone", "-q", str(origin), str(local)], check=True)  # local main = base
    _git_as(work, "checkout", "-q", "-b", "feat-ack")
    (work / "migrations").mkdir()
    (work / "migrations" / "002_ack.sql").write_text("ALTER TABLE t ADD COLUMN acknowledged_at timestamptz;\n")
    _git_as(work, "add", "-A")
    _git_as(work, "commit", "-qm", "002 ack")
    _git_as(work, "checkout", "-q", "main")
    _git_as(work, "merge", "-q", "--no-ff", "-m", "Merge PR", "feat-ack")
    _git_as(work, "push", "-q", "origin", "main")  # the PR is merged on GitHub; local main has not pulled
    return origin, local


def _order_ctx(rd, monkeypatch, local):
    monkeypatch.setattr(rd, "ROOT", local)
    # Plain git for the remote: the test origin is a local path, not a GitHub URL.
    monkeypatch.setattr(rd, "git_remote", lambda *args: rd.sh(["git", *args], cwd=local))
    for var, value in [("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.com")]:
        monkeypatch.setenv(var, value)
    ctx = rd.Ctx.__new__(rd.Ctx)
    ctx.me = "me@example.com"
    ctx._fetched = False
    ctx.last_feature_deleted_at = None
    return ctx


def test_the_repo_step_runs_before_the_002_revert_step(monkeypatch):
    rd = _load_reset_demo_for_order()
    names = [s.name for s in rd.build_steps(_order_ctx(rd, monkeypatch, ROOT))]
    assert names.index("no feat-* branch on GitHub or locally") < names.index("repo equals origin/main")
    assert names.index("repo equals origin/main") < names.index("002 reverted on main")
    assert names.index("002 reverted on main") < names.index("Git folder freshly cloned")


def test_a_behind_main_hides_002_until_it_is_fast_forwarded(tmp_path, monkeypatch):
    rd = _load_reset_demo_for_order()
    _, local = _pr_merged_on_origin(tmp_path)
    ctx = _order_ctx(rd, monkeypatch, local)
    # The old order checked the revert first: the behind local main has no 002, so it looked clean.
    assert rd.check_revert(ctx) == []
    rd.fix_repo(ctx)
    assert rd.check_revert(ctx), "after the fast-forward, 002 is on main and must be reverted"


def test_one_pass_in_the_new_order_reverts_002_and_leaves_main_at_origin(tmp_path, monkeypatch):
    rd = _load_reset_demo_for_order()
    _, local = _pr_merged_on_origin(tmp_path)
    ctx = _order_ctx(rd, monkeypatch, local)
    steps = {s.name: s for s in rd.build_steps(ctx) if s.name in ("repo equals origin/main", "002 reverted on main")}
    for name in ("repo equals origin/main", "002 reverted on main"):
        step = steps[name]
        if step.check():
            step.fix()
        assert step.check() == [], name
    assert not (local / "migrations" / "002_ack.sql").exists()
    assert _git_as(local, "rev-parse", "main") == _git_as(local, "rev-parse", "origin/main")
    # The revert is a new commit on top of the merge, pushed to origin. Nothing was rewritten.
    assert _git_as(local, "log", "--oneline", "-1", "origin/main").split(" ", 1)[1].startswith("Revert")


def test_the_revert_step_refuses_before_the_fast_forward_when_main_has_local_work(tmp_path, monkeypatch):
    rd = _load_reset_demo_for_order()
    _, local = _pr_merged_on_origin(tmp_path)
    (local / "app.py").write_text("local edit\n")
    _git_as(local, "commit", "-qam", "local only")
    ctx = _order_ctx(rd, monkeypatch, local)
    with pytest.raises(rd.reset_lib.ResetError):
        rd.fix_repo(ctx)
