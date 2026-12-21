"""H3 fixes: bundle variable overrides (item 1), fast-forward a behind main (item 5), the feature-branch
schema check (6c), and the installed-skill drift check (6d).

Fakes only, except the fast-forward tests, which use real temporary git repositories.
"""
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import reset_lib as r  # noqa: E402

GIT_FOLDER = f"/Workspace/Users/me@example.com/{'andon-live-lakebase'}"
SKILLS = ["andon-lakebase-dev", "andon-live-guardrails"]


def _load_reset_demo():
    # Registered in sys.modules before it runs: the Step dataclass looks its module up by name.
    spec = importlib.util.spec_from_file_location("reset_demo_h3", ROOT / "scripts" / "reset_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["reset_demo_h3"] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeWorkspace:
    def __init__(self, files=None):
        self.files = dict(files or {})
        self.dirs = []
        self.uploads = []

    def download(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return io.BytesIO(self.files[path])

    def upload(self, path, content, format=None, overwrite=False):
        self.files[path] = content.read()
        self.uploads.append((path, format, overwrite))

    def mkdirs(self, path):
        self.dirs.append(path)

    def get_status(self, path):
        raise FileNotFoundError(path)


class FakeRepos:
    def __init__(self, existing=None):
        self.existing = existing
        self.created, self.deleted, self.updated = [], [], []

    def delete(self, repo_id):
        self.deleted.append(repo_id)

    def create(self, url, provider, path, **kwargs):
        self.created.append((url, provider, path))
        return type("R", (), {"id": 77, "url": url, "path": path})()

    def update(self, repo_id, branch):
        self.updated.append((repo_id, branch))


def _ctx(rd, files=None, repos=None):
    ctx = rd.Ctx.__new__(rd.Ctx)
    ctx.me = "me@example.com"
    ctx._fetched = True
    ctx.last_feature_deleted_at = None
    ctx.w = type("W", (), {})()
    ctx.w.workspace = FakeWorkspace(files)
    ctx.w.repos = repos or FakeRepos()
    return ctx


# ---- item 1: bundle variable overrides ---------------------------------------------------------

def test_override_file_is_a_flat_catalog_json_with_no_wrapper():
    assert json.loads(r.bundle_overrides_bytes("my_catalog")) == {"catalog": "my_catalog"}


@pytest.mark.parametrize("value", ["", "   "])
def test_override_file_refuses_an_empty_catalog(value):
    with pytest.raises(r.ResetError, match="BUNDLE_VAR_catalog"):
        r.bundle_overrides_bytes(value)


def test_reclone_stops_before_deleting_anything_when_the_catalog_is_unset(monkeypatch):
    rd = _load_reset_demo()
    monkeypatch.delenv("BUNDLE_VAR_catalog", raising=False)
    monkeypatch.setattr(rd, "origin_repo_url", lambda: "https://github.com/example-owner/andon-live-lakebase")
    repos = FakeRepos()
    ctx = _ctx(rd, repos=repos)
    ctx.find_git_folder = lambda: type("F", (), {"id": 42, "url": "https://github.com/example-owner/andon-live-lakebase"})()
    with pytest.raises(SystemExit, match="BUNDLE_VAR_catalog"):
        rd.fix_git_folder_reclone(ctx)
    assert repos.deleted == [] and repos.created == []


def test_reclone_writes_the_override_for_dev_and_prod_after_checkout(monkeypatch):
    rd = _load_reset_demo()
    monkeypatch.setenv("BUNDLE_VAR_catalog", "my_catalog")
    monkeypatch.setattr(rd, "origin_repo_url", lambda: "https://github.com/example-owner/andon-live-lakebase")
    monkeypatch.setattr(rd, "_write_git_folder_state", lambda ctx, state: None)
    repos = FakeRepos()
    ctx = _ctx(rd, repos=repos)
    ctx.find_git_folder = lambda: None
    rd.fix_git_folder_reclone(ctx)
    root = f"/Workspace/Users/me@example.com/andon-live-lakebase/.databricks/bundle"
    for target in ("dev", "prod"):
        path = f"{root}/{target}/variable-overrides.json"
        assert json.loads(ctx.w.workspace.files[path]) == {"catalog": "my_catalog"}
        assert f"{root}/{target}" in ctx.w.workspace.dirs
    assert repos.updated == [(77, "main")]


def test_check_fails_when_an_override_is_missing_and_passes_when_both_are_present():
    rd = _load_reset_demo()
    root = "/Workspace/Users/me@example.com/andon-live-lakebase/.databricks/bundle"
    only_dev = {f"{root}/dev/variable-overrides.json": b"{}"}
    problems = rd.check_bundle_overrides(_ctx(rd, files=only_dev))
    assert len(problems) == 1
    assert problems[0].startswith("prod/variable-overrides.json missing: UI deploys will fail.")
    assert "Configure variable overrides" in problems[0]

    both = {**only_dev, f"{root}/prod/variable-overrides.json": b"{}"}
    assert rd.check_bundle_overrides(_ctx(rd, files=both)) == []


def test_fix_writes_the_overrides_without_recloning(monkeypatch):
    rd = _load_reset_demo()
    monkeypatch.setenv("BUNDLE_VAR_catalog", "my_catalog")
    repos = FakeRepos()
    ctx = _ctx(rd, repos=repos)
    rd.fix_bundle_overrides(ctx)
    assert repos.created == [] and repos.deleted == []
    assert len([p for p, _, _ in ctx.w.workspace.uploads if p.endswith("variable-overrides.json")]) == 2


def test_the_override_step_runs_right_after_the_fresh_clone():
    rd = _load_reset_demo()
    names = [s.name for s in rd.build_steps(_ctx(rd))]
    assert names.index("Git folder has bundle variable overrides") == names.index("Git folder freshly cloned") + 1


def test_a_stop_from_a_fix_ends_the_reset_with_a_clear_line(capsys):
    rd = _load_reset_demo()

    def refuse():
        raise r.ResetError("the local repo is not on main")

    steps = [rd.Step("refusing step", lambda: ["bad"], refuse)]
    ctx = _ctx(rd)
    rd.build_steps = lambda c: steps
    assert rd.run_reset(ctx, execute=True) == 1
    assert "STOP refusing step: the local repo is not on main" in capsys.readouterr().out


# ---- item 5: a local main that is behind origin/main is fast-forwarded ---------------------------

def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo_pair(tmp_path):
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    _git(upstream, "init", "-b", "main")
    (upstream / "a.txt").write_text("1\n")
    _git(upstream, "add", "a.txt")
    _git(upstream, "commit", "-m", "one")
    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(upstream), str(local)], check=True, capture_output=True)
    return upstream, local


def _advance_upstream(upstream):
    (upstream / "a.txt").write_text("2\n")
    _git(upstream, "commit", "-am", "two")


def _fix_repo_in(rd, monkeypatch, local):
    monkeypatch.setattr(rd, "ROOT", local)
    ctx = _ctx(rd)
    return ctx


def test_behind_and_clean_main_is_fast_forwarded(tmp_path, monkeypatch):
    rd = _load_reset_demo()
    upstream, local = _repo_pair(tmp_path)
    _advance_upstream(upstream)
    _git(local, "fetch", "origin")
    rd.fix_repo(_fix_repo_in(rd, monkeypatch, local))
    assert _git(local, "rev-parse", "main") == _git(local, "rev-parse", "origin/main")


def test_diverged_main_is_refused_and_left_alone(tmp_path, monkeypatch):
    rd = _load_reset_demo()
    upstream, local = _repo_pair(tmp_path)
    (local / "local.txt").write_text("mine\n")
    _git(local, "add", "local.txt")
    _git(local, "commit", "-m", "local only")
    _advance_upstream(upstream)
    _git(local, "fetch", "origin")
    before = _git(local, "rev-parse", "main")
    with pytest.raises(r.ResetError, match="diverged"):
        rd.fix_repo(_fix_repo_in(rd, monkeypatch, local))
    assert _git(local, "rev-parse", "main") == before


def test_dirty_behind_main_is_refused_and_left_alone(tmp_path, monkeypatch):
    rd = _load_reset_demo()
    upstream, local = _repo_pair(tmp_path)
    _advance_upstream(upstream)
    _git(local, "fetch", "origin")
    (local / "a.txt").write_text("edited here\n")
    before = _git(local, "rev-parse", "main")
    with pytest.raises(r.ResetError, match="diverged"):
        rd.fix_repo(_fix_repo_in(rd, monkeypatch, local))
    assert _git(local, "rev-parse", "main") == before


def test_up_to_date_main_is_a_no_op(tmp_path, monkeypatch):
    rd = _load_reset_demo()
    _, local = _repo_pair(tmp_path)
    before = _git(local, "rev-parse", "main")
    rd.fix_repo(_fix_repo_in(rd, monkeypatch, local))
    assert _git(local, "rev-parse", "main") == before


def test_a_repo_not_on_main_is_refused(tmp_path, monkeypatch):
    rd = _load_reset_demo()
    _, local = _repo_pair(tmp_path)
    _git(local, "checkout", "-b", "fix/other")
    with pytest.raises(r.ResetError, match="not on main"):
        rd.fix_repo(_fix_repo_in(rd, monkeypatch, local))


# ---- 6c: the new migration's columns are on the feature branch, and not on dev or production ----

ACK_SQL = """-- 002_ack.sql
ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_by text;
ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz;
-- ADD COLUMN ignored_in_a_comment int
"""


def test_added_columns_reads_add_column_statements_and_skips_comments():
    assert r.added_columns(ACK_SQL) == ["acknowledged_by", "acknowledged_at"]


def test_added_columns_accepts_a_plain_add_column_and_dedupes():
    sql = "ALTER TABLE t ADD COLUMN a int;\nALTER TABLE t ADD COLUMN a int;"
    assert r.added_columns(sql) == ["a"]


def test_added_columns_matches_add_without_column_and_ignores_add_constraint():
    sql = """
    ALTER TABLE andon.line_stops ADD acknowledged_by text;
    ALTER TABLE andon.line_stops ADD IF NOT EXISTS acknowledged_at timestamptz;
    ALTER TABLE andon.line_stops ADD CONSTRAINT line_stops_ack_chk CHECK (true) NOT VALID;
    """
    assert r.added_columns(sql) == ["acknowledged_by", "acknowledged_at"]


def test_added_columns_raises_on_unparseable_add_clause():
    with pytest.raises(r.ResetError, match="could not parse ADD clause"):
        r.added_columns('ALTER TABLE andon.line_stops ADD "quoted col" text;')


def test_feature_check_fails_on_unparseable_add_clause(monkeypatch, capsys):
    rd = _load_reset_demo()
    conns = {
        "feat-ack": FakeConn(BASE_COLS),
        "dev": FakeConn(BASE_COLS),
        "production": FakeConn(BASE_COLS),
    }
    ctx = _feature_ctx(rd, monkeypatch, "feat-ack", conns, migration='ALTER TABLE t ADD "bad" text;')
    assert rd.run_feature_check(ctx, "feat-ack") == 1
    out = capsys.readouterr().out
    assert "FAIL 002_ack.sql: could not parse ADD clause" in out


def test_feature_check_fails_when_migration_adds_zero_columns(monkeypatch, capsys):
    rd = _load_reset_demo()
    conns = {
        "feat-ack": FakeConn(BASE_COLS),
        "dev": FakeConn(BASE_COLS),
        "production": FakeConn(BASE_COLS),
    }
    ctx = _feature_ctx(rd, monkeypatch, "feat-ack", conns, migration="ALTER TABLE t ADD CONSTRAINT c CHECK (true);")
    assert rd.run_feature_check(ctx, "feat-ack") == 1
    assert "FAIL the Git folder has no new migration that adds a column" in capsys.readouterr().out


BASE_COLS = ["id", "status", "station_id"]


def test_feature_schema_is_ok_only_when_feature_has_the_columns_and_dev_and_prod_do_not():
    present = {"feat-ack": BASE_COLS + ["acknowledged_by", "acknowledged_at"], "dev": BASE_COLS, "production": BASE_COLS}
    assert r.feature_schema_problems("feat-ack", ["acknowledged_by", "acknowledged_at"], present) == []


def test_feature_schema_reports_missing_columns_on_the_feature_branch():
    present = {"feat-ack": BASE_COLS + ["acknowledged_by"], "dev": BASE_COLS, "production": BASE_COLS}
    assert r.feature_schema_problems("feat-ack", ["acknowledged_by", "acknowledged_at"], present) == [
        "feat-ack is missing acknowledged_at"]


@pytest.mark.parametrize("branch", ["dev", "production"])
def test_feature_schema_fails_when_dev_or_production_already_has_the_columns(branch):
    present = {"feat-ack": BASE_COLS + ["acknowledged_at"], "dev": BASE_COLS, "production": BASE_COLS}
    present[branch] = BASE_COLS + ["acknowledged_at"]
    problems = r.feature_schema_problems("feat-ack", ["acknowledged_at"], present)
    assert problems == [f"{branch} already has acknowledged_at (it must not)"]


def test_feature_schema_fails_when_the_folder_has_no_new_column_migration():
    assert r.feature_schema_problems("feat-ack", [], {}) == ["the Git folder has no new migration that adds a column"]


class _Cur:
    def __init__(self, rows, log):
        self.rows, self.log = rows, log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.log.append(sql)

    def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, cols):
        self.cols = cols
        self.sql = []
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return _Cur([(c,) for c in self.cols], self.sql)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def _feature_ctx(rd, monkeypatch, folder_branch, conns, migration=ACK_SQL):
    monkeypatch.setattr(rd, "_git_folder_extras", lambda ctx, rel_dir: ["002_ack.sql"] if rel_dir == "migrations" else [])
    ctx = _ctx(rd, files={f"{GIT_FOLDER}/migrations/002_ack.sql": migration.encode()})
    ctx.git_folder = lambda: type("F", (), {"branch": folder_branch})()
    ctx.conn = lambda branch: conns[branch]
    return ctx


def test_feature_check_ok_path_uses_read_only_transactions_on_all_three_branches(monkeypatch, capsys):
    rd = _load_reset_demo()
    conns = {
        "feat-ack": FakeConn(BASE_COLS + ["acknowledged_by", "acknowledged_at"]),
        "dev": FakeConn(BASE_COLS),
        "production": FakeConn(BASE_COLS),
    }
    ctx = _feature_ctx(rd, monkeypatch, "feat-ack", conns)
    assert rd.run_feature_check(ctx, "feat-ack") == 0
    assert "ok   feat-ack has acknowledged_by, acknowledged_at; dev and production do not" in capsys.readouterr().out
    for conn in conns.values():
        assert conn.sql[0] == "SET TRANSACTION READ ONLY"
        assert conn.rolled_back and conn.closed
        assert all("INSERT" not in s.upper() and "UPDATE" not in s.upper() for s in conn.sql)


def test_feature_check_fails_and_prints_the_problem_when_dev_has_the_column(monkeypatch, capsys):
    rd = _load_reset_demo()
    conns = {
        "feat-ack": FakeConn(BASE_COLS + ["acknowledged_by", "acknowledged_at"]),
        "dev": FakeConn(BASE_COLS + ["acknowledged_at"]),
        "production": FakeConn(BASE_COLS),
    }
    ctx = _feature_ctx(rd, monkeypatch, "feat-ack", conns)
    assert rd.run_feature_check(ctx, "feat-ack") == 1
    assert "FAIL dev already has acknowledged_at (it must not)" in capsys.readouterr().out


def test_feature_check_refuses_when_the_git_folder_is_on_another_branch(monkeypatch, capsys):
    rd = _load_reset_demo()
    conns = {
        "feat-ack": FakeConn(BASE_COLS + ["acknowledged_by", "acknowledged_at"]),
        "dev": FakeConn(BASE_COLS),
        "production": FakeConn(BASE_COLS),
    }
    ctx = _feature_ctx(rd, monkeypatch, "main", conns)
    assert rd.run_feature_check(ctx, "feat-ack") == 1
    assert "the Git folder is on main, not feat-ack" in capsys.readouterr().out


def test_feature_check_refuses_a_name_that_is_not_a_feature_branch(monkeypatch):
    rd = _load_reset_demo()
    ctx = _feature_ctx(rd, monkeypatch, "main", {})
    with pytest.raises(r.ResetError, match="not a feature branch"):
        rd.check_feature(ctx, "main")


# ---- 6d: the installed skills must match the repo byte for byte ---------------------------------

def _repo_skill_bytes(skill):
    return (ROOT / "skills" / skill / "SKILL.md").read_bytes()


def _user_path(skill):
    return f"/Workspace/Users/me@example.com/.assistant/skills/{skill}/SKILL.md"


def _workspace_path(skill):
    return f"/Workspace/.assistant/skills/{skill}/SKILL.md"


def test_skill_drift_is_a_problem_when_the_user_copy_is_missing_or_different():
    assert r.skill_drift_problems("s", b"x", None, "CMD") == ["s: not installed in your folder; run CMD"]
    assert r.skill_drift_problems("s", b"x", b"y", "CMD") == ["s: installed copy differs from skills/s/SKILL.md; run CMD"]
    assert r.skill_drift_problems("s", b"x", b"x", "CMD") == []


def test_matching_user_copies_pass_and_a_stale_copy_fails():
    rd = _load_reset_demo()
    files = {_user_path(s): _repo_skill_bytes(s) for s in SKILLS}
    assert rd.check_skill_drift(_ctx(rd, files=files)) == ([], [])

    files[_user_path(SKILLS[0])] = b"an older copy"
    problems, warnings = rd.check_skill_drift(_ctx(rd, files=files))
    assert problems == [f"{SKILLS[0]}: installed copy differs from skills/{SKILLS[0]}/SKILL.md; "
                        "run scripts/install-skills.sh -p <profile>"]
    assert warnings == []


def test_a_different_workspace_wide_copy_is_only_a_warning():
    rd = _load_reset_demo()
    files = {_user_path(s): _repo_skill_bytes(s) for s in SKILLS}
    files[_workspace_path(SKILLS[1])] = b"someone else's copy"
    problems, warnings = rd.check_skill_drift(_ctx(rd, files=files))
    assert problems == []
    assert warnings == [f"{SKILLS[1]}: the workspace-wide copy differs from skills/{SKILLS[1]}/SKILL.md (warning only)"]


def test_run_check_only_checks_skills_when_asked(monkeypatch, capsys):
    rd = _load_reset_demo()
    monkeypatch.setattr(rd, "build_steps", lambda ctx: [])
    monkeypatch.setattr(rd, "check_promotion", lambda ctx, t: (True, "OK"))
    calls = []
    monkeypatch.setattr(rd, "check_skill_drift", lambda ctx: (calls.append(1) or ([], [])))
    assert rd.run_check(object(), include_promotion=True) == 0
    assert calls == []
    assert rd.run_check(_ctx(rd), include_promotion=True, include_skills=True) == 0
    assert calls == [1]
    assert "ok   installed Genie Code skills match skills/" in capsys.readouterr().out


# ---- item 3: publish_check.sh, read only, with a fake gh on PATH -------------------------------

PUBLISH_CHECK = ROOT / "scripts" / "publish_check.sh"
FAKE_GH = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_GH_LOG"
case "$*" in
  *actions/runs*) [ -n "${FAKE_GH_FAIL_RUNS:-}" ] && exit 1; printf '%s\\n' "${FAKE_GH_RUNS:-0}" ;;
  *commits*) printf '%s\\n' "${FAKE_GH_COMMITS:-1}" ;;
  *branches*) printf '%b\\n' "${FAKE_GH_BRANCHES-main}" ;;
esac
exit 0
"""


@pytest.fixture
def gh_env(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    log = tmp_path / "gh.log"
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    for var in ("FAKE_GH_RUNS", "FAKE_GH_COMMITS", "FAKE_GH_BRANCHES", "FAKE_GH_FAIL_RUNS"):
        monkeypatch.delenv(var, raising=False)
    return log


def _publish_check(*args):
    return subprocess.run(["bash", str(PUBLISH_CHECK), *args], capture_output=True, text=True)


def test_publish_check_passes_when_runs_commits_and_branches_are_clean(gh_env):
    r_ = _publish_check("owner/repo")
    assert r_.returncode == 0, r_.stdout + r_.stderr
    assert "OK: owner/repo has no Actions runs, one commit on main, and only the main branch" in r_.stdout


def test_publish_check_fails_with_a_reason_for_each_problem(gh_env, monkeypatch):
    monkeypatch.setenv("FAKE_GH_RUNS", "3")
    monkeypatch.setenv("FAKE_GH_COMMITS", "2")
    monkeypatch.setenv("FAKE_GH_BRANCHES", "main\\nfeat-x")
    r_ = _publish_check("owner/repo")
    assert r_.returncode == 1
    assert "3 Actions workflow run(s)" in r_.stdout
    assert "main has 2 commits" in r_.stdout
    assert "branch 'feat-x' exists besides main" in r_.stdout
    assert "3 check(s) failed for owner/repo" in r_.stdout


def test_publish_check_stops_when_gh_cannot_list_the_runs(gh_env, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_RUNS", "1")
    r_ = _publish_check("owner/repo")
    assert r_.returncode == 1 and "cannot list Actions runs for owner/repo" in r_.stdout


def test_publish_check_asks_github_only_with_read_requests(gh_env):
    _publish_check("owner/repo")
    calls = gh_env.read_text().splitlines()
    assert len(calls) == 3
    assert all("--method GET" in c for c in calls)
    assert any("repos/owner/repo/actions/runs" in c for c in calls)
    assert any("repos/owner/repo/commits?sha=main" in c for c in calls)
    assert any("repos/owner/repo/branches" in c for c in calls)


def test_publish_check_rejects_a_repo_that_is_not_owner_slash_name(gh_env):
    r_ = _publish_check("nope")
    assert r_.returncode == 1 and "'nope' is not owner/repo" in r_.stderr
    assert not gh_env.exists()


def test_publish_check_fails_on_empty_branch_list(gh_env, monkeypatch):
    monkeypatch.setenv("FAKE_GH_BRANCHES", "")
    r_ = _publish_check("owner/repo")
    assert r_.returncode == 1 and "owner/repo has no main branch" in r_.stdout


def test_publish_check_script_is_valid_bash():
    r_ = subprocess.run(["bash", "-n", str(PUBLISH_CHECK)], capture_output=True, text=True)
    assert r_.returncode == 0, r_.stderr
