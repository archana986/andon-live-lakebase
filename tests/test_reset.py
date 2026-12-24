"""Unit tests for the demo reset: branch name rules, stop baseline, the git revert of 002, and dry-run safety."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import reset_lib as r  # noqa: E402


# ---- branch names -------------------------------------------------------------

@pytest.mark.parametrize("name", ["feat-ack", "recover-0915", "recover-2359", "fb-wp9", "fb-test-1", "try-1", "try-12"])
def test_demo_branches_are_resettable(name):
    assert r.is_resettable_branch(name)


@pytest.mark.parametrize(
    "name",
    ["dev", "production", "main", "", "feat-ack2", "feat-ackx", "recover-1", "recover-12345", "recover-abcd", "try-", "try-x", "fb-", "FB-x", "dev-copy", "my-feature"],
)
def test_everything_else_is_never_deleted(name):
    assert not r.is_resettable_branch(name)
    with pytest.raises(r.ResetError):
        r.assert_deletable(name)


def test_branches_to_delete_keeps_dev_and_production_and_unknowns():
    names = ["production", "dev", "feat-ack", "try-2", "recover-0101", "someone-elses-branch", "fb-a"]
    assert r.branches_to_delete(names) == ["fb-a", "feat-ack", "recover-0101", "try-2"]


# ---- stop baseline ------------------------------------------------------------

class Cur:
    def __init__(self, conn):
        self.c = conn
        self.rowcount = 0
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.c.log.append((" ".join(sql.split()), params))
        out = self.c.answers.pop(0) if self.c.answers else ([], 0)
        self._rows, self.rowcount = out

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0]


class Conn:
    def __init__(self, answers=()):
        self.answers = list(answers)
        self.log = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return Cur(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def sqls(self):
        return [s for s, _ in self.log]


GOOD = {"counts": {"OPEN": 6, "CLOSED": 194}, "extra": 0, "fingerprint": r.BASELINE_FINGERPRINT}


def test_baseline_is_consistent():
    assert sorted(r.BASELINE_OPEN) == list(range(195, 201))
    assert sum(r.BASELINE_COUNTS.values()) == r.BASELINE_MAX_ID
    assert set(r.BASELINE_OPEN) <= set(range(1, r.BASELINE_MAX_ID + 1))


def test_clean_state_has_no_problems():
    assert r.stop_problems(GOOD) == []


def test_each_kind_of_drift_is_reported():
    assert any("above id 200" in p for p in r.stop_problems({**GOOD, "extra": 3}))
    assert any("counts" in p for p in r.stop_problems({**GOOD, "counts": {"OPEN": 5, "CLOSED": 195}}))
    assert any("differ" in p for p in r.stop_problems({**GOOD, "fingerprint": "x"}))
    assert len(r.stop_problems({"counts": {}, "extra": 1, "fingerprint": None})) == 3


def test_stop_state_reads_only_and_ends_the_transaction():
    conn = Conn([([("OPEN", 6), ("CLOSED", 194)], 0), ([(0,)], 0), ([("abc",)], 0), ([(5,)], 0)])
    st = r.stop_state(conn)
    assert st == {"counts": {"OPEN": 6, "CLOSED": 194}, "extra": 0, "fingerprint": "abc", "newest_open_age_min": 5}
    assert not any(s.startswith(("DELETE", "UPDATE", "INSERT")) for s in conn.sqls())
    assert conn.rollbacks == 1 and conn.commits == 0


def test_restore_stops_runs_as_owner_deletes_only_above_baseline_and_commits():
    conn = Conn([([], 0), ([], 3), ([], 2)] + [([], 1)] * 6 + [([(200,)], 0), ([], 0)])
    changed = r.restore_stops(conn, log=lambda *_: None)
    sqls = conn.sqls()
    assert sqls[0] == "SET ROLE app_schema_owner"
    deletes = [(s, p) for s, p in conn.log if s.startswith("DELETE")]
    assert deletes == [("DELETE FROM andon.line_stops WHERE stop_id > %s", (200,))]
    assert changed == {"deleted": 3, "reopened": 2, "restored_rows": 6}
    assert sqls[-1] == "RESET ROLE"
    assert conn.commits == 1
    joined = " ".join(sqls).upper()
    assert "TRUNCATE" not in joined and "DROP " not in joined and "GRANT" not in joined


def test_restore_stops_reopens_with_closed_at_cleared():
    conn = Conn()
    r.restore_stops(conn, log=lambda *_: None)
    update = next(s for s in conn.sqls() if s.startswith("UPDATE andon.line_stops SET status = 'OPEN'"))
    assert "closed_at = NULL" in update


# ---- ledger ---------------------------------------------------------------------

def test_ledger_problems():
    assert r.ledger_problems({"versions": ["001_init"], "ack_columns": 0}) == []
    assert any("002_ack" in p for p in r.ledger_problems({"versions": ["001_init", "002_ack"], "ack_columns": 2}))
    assert any("acknowledgement" in p for p in r.ledger_problems({"versions": ["001_init"], "ack_columns": 2}))
    assert any("lacks" in p for p in r.ledger_problems({"versions": [], "ack_columns": 0}))


# ---- git revert (real git in a temp repo) -------------------------------------------

def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env={
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com", "HOME": str(cwd), "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }).stdout


def _runner(cwd):
    def run(cmd):
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        if p.returncode:
            raise RuntimeError(p.stderr)
        return p.stdout
    return run


def _repo(tmp_path, style):
    d = tmp_path / "repo"
    d.mkdir()
    _git(d, "init", "-q", "-b", "main")
    (d / "migrations").mkdir()
    (d / "migrations" / "001_init.sql").write_text("-- 1\n")
    (d / "app.py").write_text("v1\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "base")
    _git(d, "checkout", "-q", "-b", "feat-ack")
    (d / "migrations" / "002_ack.sql").write_text("-- 2\n")
    (d / "app.py").write_text("v2\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "002")
    _git(d, "checkout", "-q", "main")
    if style == "merge":
        _git(d, "merge", "--no-ff", "-qm", "Merge PR", "feat-ack")
    else:
        _git(d, "merge", "--squash", "-q", "feat-ack")
        _git(d, "commit", "-qm", "002 squashed")
    return d


@pytest.mark.parametrize("style", ["merge", "squash"])
def test_revert_removes_002_with_a_new_commit_and_no_history_rewrite(tmp_path, style):
    d = _repo(tmp_path, style)
    run = _runner(d)
    before = _git(d, "rev-parse", "HEAD").strip()
    hero = r.hero_commit_to_revert(run)
    assert hero is not None
    sha, is_merge = hero
    assert is_merge == (style == "merge")
    _git(d, *r.revert_command(sha, is_merge)[1:])
    assert not (d / "migrations" / "002_ack.sql").exists()
    assert (d / "app.py").read_text() == "v1\n"
    # history kept: the old head is still an ancestor, and exactly one commit was added
    _git(d, "merge-base", "--is-ancestor", before, "HEAD")
    assert _git(d, "rev-list", "--count", f"{before}..HEAD").strip() == "1"
    assert r.hero_commit_to_revert(run) is None  # nothing left to revert: idempotent


def test_a_second_cycle_reverts_the_newest_addition(tmp_path):
    d = _repo(tmp_path, "merge")
    run = _runner(d)
    sha, m = r.hero_commit_to_revert(run)
    _git(d, *r.revert_command(sha, m)[1:])
    _git(d, "checkout", "-q", "-b", "feat-ack-2")
    (d / "migrations" / "002_ack.sql").write_text("-- 2 again\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "002 again")
    _git(d, "checkout", "-q", "main")
    _git(d, "merge", "--no-ff", "-qm", "Merge PR 2", "feat-ack-2")
    sha2, m2 = r.hero_commit_to_revert(run)
    assert sha2 != sha and m2 is True
    _git(d, *r.revert_command(sha2, m2)[1:])
    assert not (d / "migrations" / "002_ack.sql").exists()


def test_no_002_on_main_means_nothing_to_do(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    _git(d, "init", "-q", "-b", "main")
    (d / "x").write_text("x")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "x")
    assert r.hero_commit_to_revert(_runner(d)) is None


def test_revert_command_uses_mainline_only_for_merges():
    assert r.revert_command("abc", True) == ["git", "revert", "--no-edit", "-m", "1", "abc"]
    assert r.revert_command("abc", False) == ["git", "revert", "--no-edit", "abc"]


def _fake_runner(outputs):
    def run(cmd):
        v = outputs[" ".join(cmd)]
        if isinstance(v, Exception):
            raise v
        return v
    return run


def test_push_guard_rejects_other_branch_dirty_tree_and_unpushed_commits():
    ok = {"git rev-parse --abbrev-ref HEAD": "main\n", "git status --porcelain --untracked-files=no": "", "git rev-list origin/main..main": ""}
    r.assert_safe_to_push_main(_fake_runner(ok))
    with pytest.raises(r.ResetError, match="feat-ack"):
        r.assert_safe_to_push_main(_fake_runner({**ok, "git rev-parse --abbrev-ref HEAD": "feat-ack\n"}))
    with pytest.raises(r.ResetError, match="uncommitted"):
        r.assert_safe_to_push_main(_fake_runner({**ok, "git status --porcelain --untracked-files=no": " M app.py\n"}))
    with pytest.raises(r.ResetError, match="2 commits"):
        r.assert_safe_to_push_main(_fake_runner({**ok, "git rev-list origin/main..main": "a\nb\n"}))


# ---- the script: dry run changes nothing, --check never fixes ------------------------

def _load_script():
    spec = importlib.util.spec_from_file_location("reset_demo", ROOT / "scripts" / "reset_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["reset_demo"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_dry_run_and_check_never_call_a_fix(monkeypatch, capsys):
    script = _load_script()
    calls = []
    steps = [
        script.Step("clean", lambda: [], lambda: calls.append("clean")),
        script.Step("dirty", lambda: ["something is off"], lambda: calls.append("dirty")),
    ]
    monkeypatch.setattr(script, "build_steps", lambda ctx: steps)
    assert script.run_reset(object(), execute=False) == 0
    assert script.run_check(object()) == 1
    assert calls == []
    out = capsys.readouterr().out
    assert "WOULD dirty" in out and "nothing was changed" in out
    assert "Starting state NOT OK" in out


def test_check_prints_the_ok_line_only_when_everything_passes(monkeypatch, capsys):
    script = _load_script()
    monkeypatch.setattr(script, "build_steps", lambda ctx: [script.Step("a", lambda: [], lambda: None)])
    assert script.run_check(object()) == 0
    assert "Starting state OK" in capsys.readouterr().out


def test_execute_runs_fix_then_rechecks_and_stops_if_still_broken(monkeypatch, capsys):
    script = _load_script()
    state = {"broken": True}
    steps = [
        script.Step("first", lambda: ["bad"] if state["broken"] else [], lambda: state.update(broken=False)),
        script.Step("never", lambda: ["bad"], lambda: None),
    ]
    monkeypatch.setattr(script, "build_steps", lambda ctx: steps)
    monkeypatch.setattr(script, "warm", lambda ctx: None)
    assert script.run_reset(object(), execute=True) == 1  # second step cannot be fixed
    assert "FAILED never" in capsys.readouterr().out
    assert state["broken"] is False


def test_the_script_has_no_force_push_and_no_branch_reset():
    text = (ROOT / "scripts" / "reset_demo.py").read_text() + (ROOT / "src" / "andon_lakebase" / "reset_lib.py").read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(("#", '"""')))
    assert "--force" not in code and "push -f" not in code and "reset --hard" not in code
    assert "reset_branch" not in code
    assert "delete_branch" in code and "assert_deletable" in code


def test_wrapper_scripts_exist_and_are_executable():
    for name in ("reset-demo.sh", "warm.sh"):
        p = ROOT / "scripts" / name
        assert p.is_file() and p.stat().st_mode & 0o111


def test_prod_bundle_commands_get_the_deployer_id_from_a_name_lookup_not_a_file(monkeypatch):
    monkeypatch.setenv("BUNDLE_VAR_catalog", "some_catalog")  # the bundle needs the catalog (no default)
    script = _load_script()
    seen = []
    monkeypatch.setattr(script, "sh", lambda cmd, check=True, cwd=None, env=None: seen.append((cmd, env)) or "")
    monkeypatch.setattr(script.migrate_lib, "deployer_application_id", lambda w: "11111111-2222-3333-4444-555555555555")
    ctx = script.Ctx.__new__(script.Ctx)
    ctx.profile, ctx.w = "p", object()
    ctx.bundle("deploy", "-t", "prod")
    ctx.bundle("run", "migrate", "-t", "prod", "--params", "confirm_prod=yes")
    ctx.bundle("deploy", "-t", "dev")
    prod_envs = [e for c, e in seen if "prod" in c]
    assert [e["BUNDLE_VAR_deployer_sp"] for e in prod_envs] == ["11111111-2222-3333-4444-555555555555"] * 2
    dev_env = next(e for c, e in seen if "dev" in c)
    assert "BUNDLE_VAR_deployer_sp" not in dev_env or dev_env["BUNDLE_VAR_deployer_sp"] != "11111111-2222-3333-4444-555555555555"


def test_deployer_lookup_is_cached_and_fails_closed(monkeypatch):
    script = _load_script()
    calls = []
    monkeypatch.setattr(script.migrate_lib, "deployer_application_id", lambda w: calls.append(1) or "id-1")
    ctx = script.Ctx.__new__(script.Ctx)
    ctx.w = object()
    assert ctx.deployer_id() == ctx.deployer_id() == "id-1" and len(calls) == 1

    def boom(w):
        raise script.migrate_lib.TargetError("no match")

    monkeypatch.setattr(script.migrate_lib, "deployer_application_id", boom)
    ctx2 = script.Ctx.__new__(script.Ctx)
    ctx2.w = object()
    with pytest.raises(script.migrate_lib.TargetError):
        ctx2.deployer_id()


# ---- Git folder leftovers (G3 run 3: Genie Code edits survive a branch switch) ---------------------

class _Obj:
    def __init__(self, path):
        self.path = path


class _FakeWorkspace:
    def __init__(self, files, listing):
        self.files, self.listing, self.uploaded, self.deleted = files, listing, [], []

    def download(self, path):
        import io

        if path not in self.files:
            raise FileNotFoundError(path)
        return io.BytesIO(self.files[path])

    def list(self, path):
        return [_Obj(f"{path}/{n}") for n in self.listing.get(path, [])]

    def upload(self, path, content, format=None, overwrite=False):
        self.files[path] = content.read()
        self.uploaded.append(path)

    def delete(self, path):
        self.deleted.append(path)


def _git_ctx(script, monkeypatch, tmp_path, edited=(), extra=()):
    monkeypatch.setattr(script, "ROOT", tmp_path)
    monkeypatch.setattr(script, "_origin_main_bytes", lambda rel: b"main " + rel.encode())
    monkeypatch.setattr(script, "_origin_main_dir_names", lambda rel_dir: {"001.txt"})
    ctx = script.Ctx.__new__(script.Ctx)
    ctx.me = "me@x.com"
    ctx._fetched = True
    base = f"/Workspace/Users/me@x.com/{script.GIT_FOLDER_NAME}"
    files = {f"{base}/{rel}": (b"agent edit" if rel in edited else b"main " + rel.encode()) for rel in script.GIT_FOLDER_EDITED_FILES}
    listing = {f"{base}/{d}": ["001.txt", *([extra[0][1]] if extra and extra[0][0] == d else [])] for d in script.GIT_FOLDER_ADD_DIRS}
    ctx.w = type("W", (), {})()
    ctx.w.workspace = _FakeWorkspace(files, listing)
    return ctx, base


def test_clean_git_folder_has_no_problems(monkeypatch, tmp_path):
    script = _load_script()
    ctx, _ = _git_ctx(script, monkeypatch, tmp_path)
    assert script.check_git_folder_clean(ctx) == []


def test_edited_file_and_added_file_are_reported_and_fixed(monkeypatch, tmp_path):
    script = _load_script()
    ctx, base = _git_ctx(script, monkeypatch, tmp_path, edited=("app/app.py",), extra=(("migrations", "002_ack.sql"),))
    problems = script.check_git_folder_clean(ctx)
    assert any("app/app.py has uncommitted edits" in p for p in problems)
    assert any("extra file migrations/002_ack.sql" in p for p in problems)
    script.fix_git_folder_clean(ctx)
    assert ctx.w.workspace.uploaded == [f"{base}/app/app.py"]
    assert ctx.w.workspace.deleted == [f"{base}/migrations/002_ack.sql"]
    assert ctx.w.workspace.files[f"{base}/app/app.py"] == b"main app/app.py"


def test_clean_git_folder_check_changes_nothing(monkeypatch, tmp_path):
    script = _load_script()
    ctx, _ = _git_ctx(script, monkeypatch, tmp_path, edited=("app/app.py",), extra=(("migrations", "002_ack.sql"),))
    script.check_git_folder_clean(ctx)
    assert ctx.w.workspace.uploaded == [] and ctx.w.workspace.deleted == []


def test_stale_seed_times_are_a_problem_and_fresh_ones_are_not():
    assert r.stop_problems({**GOOD, "newest_open_age_min": 30}) == []
    assert any("stale" in p for p in r.stop_problems({**GOOD, "newest_open_age_min": 14674}))


def test_refresh_times_shifts_only_baseline_rows_as_owner_and_commits():
    conn = Conn([([], 0), ([], 200), ([], 0)])
    n = r.refresh_times(conn, log=lambda *_: None)
    sqls = conn.sqls()
    assert n == 200
    assert sqls[0] == "SET ROLE app_schema_owner" and sqls[-1] == "RESET ROLE"
    assert sqls[1].startswith("UPDATE andon.line_stops SET raised_at = raised_at + d.delta")
    assert "stop_id <= 200" in sqls[1] and "DELETE" not in sqls[1].upper()
    assert conn.commits == 1


def test_learner_check_skips_stage_only_rules():
    from andon_lakebase import setup_lib as s
    stale = r.stop_problems({**GOOD, "newest_open_age_min": 86})[0]
    extra = r.stop_problems({**GOOD, "extra": 1})[0]
    assert s.stage_only("dev", stale) and s.stage_only("production", stale)
    assert s.stage_only("production", extra)          # the learner's #201 from step 1.3
    assert not s.stage_only("dev", extra)             # extra stops on dev are still a problem
    differ = r.stop_problems({**GOOD, "fingerprint": "x"})[0]
    assert not s.stage_only("production", differ)     # changed seed rows are still a problem


def test_remove_everything_also_deletes_the_installed_skills_and_has_a_cli_mode():
    lib = (ROOT / "src" / "andon_lakebase" / "setup_lib.py").read_text()
    body = lib.split("def remove_everything", 1)[1].split("\ndef ", 1)[0]
    assert ".assistant/skills" in body
    assert '"--remove"' in (ROOT / "scripts" / "reset_demo.py").read_text()
