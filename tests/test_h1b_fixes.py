"""H1b fixes (Git folder re-clone, standalone CI project, UI status fixes, origin/main comparison).

Fakes only: no network, no live workspace.
"""
import importlib.util
import io
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import ci_lib, reset_lib as r, synth_data  # noqa: E402


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---- Part 1: Git folder re-clone, exact-url guard, step order, state round trip ----

@pytest.mark.parametrize(
    "raw, expected",
    [
        ("https://github.com/org/andon-live-lakebase.git", "https://github.com/org/andon-live-lakebase"),
        ("https://GitHub.com/org/andon-live-lakebase/", "https://github.com/org/andon-live-lakebase"),
        ("git@github.com:org/andon-live-lakebase.git", "https://github.com/org/andon-live-lakebase"),
        ("https://user:example@github.com/org/andon-live-lakebase.git", "https://github.com/org/andon-live-lakebase"),
        ("", ""),
    ],
)
def test_normalize_repo_url(raw, expected):
    assert r.normalize_repo_url(raw) == expected


def test_assert_matching_repo_url_accepts_same_repo_and_refuses_other():
    assert (
        r.assert_matching_repo_url(
            "https://github.com/org/andon-live-lakebase.git",
            "git@github.com:org/andon-live-lakebase.git",
        )
        == "https://github.com/org/andon-live-lakebase"
    )
    with pytest.raises(r.ResetError, match="Refusing to delete Git folder"):
        r.assert_matching_repo_url(
            "https://github.com/other/different-repo",
            "https://github.com/org/andon-live-lakebase",
        )
    with pytest.raises(r.ResetError, match="Refusing to delete Git folder"):
        r.assert_matching_repo_url(None, "https://github.com/org/andon-live-lakebase")


def test_git_folder_state_file_round_trip():
    ids = {
        "folder": 1001,
        "AGENTS.md": 1002,
        "skills": 1003,
        "databricks.yml": 1004,
        "notebooks/pitr_01_bad_update": 1005,
        "notebooks/pitr_02_recover": 1006,
    }
    state = r.build_git_folder_state(
        repo_id=1001,
        url="https://github.com/org/andon-live-lakebase.git",
        path="/Workspace/Users/me@example.com/andon-live-lakebase",
        cloned_at="2026-12-16T22:00:05+00:00",
        ids=ids,
        last_feature_deleted_at="2026-12-16T22:00:00+00:00",
    )
    raw = r.serialize_git_folder_state(state)
    parsed = r.parse_git_folder_state(raw)
    assert parsed == state
    assert r.git_folder_fresh_problems(parsed, actual_repo_id=1001) == []


def test_git_folder_fresh_problems_catches_missing_id_mismatch_and_stale_clone():
    assert any("state file is missing" in p for p in r.git_folder_fresh_problems(None, actual_repo_id=10))
    assert any("Git folder is missing" in p for p in r.git_folder_fresh_problems({}, actual_repo_id=None))

    state = r.build_git_folder_state(
        repo_id=10,
        url="https://github.com/org/andon-live-lakebase",
        path="/Workspace/Users/me@example.com/andon-live-lakebase",
        cloned_at="2026-12-16T21:00:00+00:00",
        ids={"folder": 10},
    )
    assert any("differs" in p for p in r.git_folder_fresh_problems(state, actual_repo_id=99))
    assert any(
        "not after the last feat-* branch was deleted" in p
        for p in r.git_folder_fresh_problems(
            state,
            actual_repo_id=10,
            last_feature_deleted_at="2026-12-16T21:05:00+00:00",
        )
    )
    assert (
        r.git_folder_fresh_problems(
            state,
            actual_repo_id=10,
            last_feature_deleted_at="2026-12-16T20:55:00+00:00",
        )
        == []
    )


class _FakeRepo:
    def __init__(self, repo_id, path, url, branch="main"):
        self.id = repo_id
        self.path = path
        self.url = url
        self.branch = branch
        self.head_commit_id = "abc1234"


class _FakeReposAPI:
    def __init__(self, initial):
        self.repos = list(initial)
        self.deleted_ids = []
        self.created = []
        self.updated = []
        self._next_id = 500

    def list(self, path_prefix=""):
        return []  # H1c: repos.list can return nothing for a newly cloned Git folder

    def get(self, repo_id):
        for repo in self.repos:
            if repo.id == repo_id:
                return repo
        raise KeyError(f"repo {repo_id} not found")

    def delete(self, repo_id):
        self.deleted_ids.append(repo_id)
        self.repos = [repo for repo in self.repos if repo.id != repo_id]

    def create(self, url, provider, path, git_credential_id=None):
        self._next_id += 1
        repo = _FakeRepo(self._next_id, path, url, branch="main")
        self.repos.append(repo)
        self.created.append((url, provider, path))
        return repo

    def update(self, repo_id, branch):
        self.updated.append((repo_id, branch))
        for repo in self.repos:
            if repo.id == repo_id:
                repo.branch = branch


class _FakeWsStateAPI:
    def __init__(self, repos_api=None):
        self.files = {}
        self.dirs = []
        self.deleted_paths = []
        self.object_ids = {}
        self.status_paths = []
        self._repos_api = repos_api

    def mkdirs(self, path):
        self.dirs.append(path)

    def upload(self, path, content, format=None, overwrite=False):
        self.files[path] = content.read()

    def download(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return io.BytesIO(self.files[path])

    def get_status(self, path):
        self.status_paths.append(path)
        if self._repos_api is not None:
            for repo in self._repos_api.repos:
                if path == f"/Workspace{repo.path}":
                    return type("S", (), {"object_id": repo.id})()
        if path.endswith(".ipynb"):
            raise FileNotFoundError(path)
        return type("S", (), {"object_id": self.object_ids.get(path, 9000 + len(path))})()

    def delete(self, path):
        self.deleted_paths.append(path)


def test_reclone_refuses_when_existing_repo_url_differs(monkeypatch):
    rd = _load_module("reset_demo", "scripts/reset_demo.py")
    monkeypatch.setattr(rd, "origin_repo_url", lambda: "https://github.com/org/andon-live-lakebase")

    ctx = rd.Ctx.__new__(rd.Ctx)
    ctx.me = "me@example.com"
    ctx.last_feature_deleted_at = None
    repos_api = _FakeReposAPI([
        _FakeRepo(42, "/Users/me@example.com/andon-live-lakebase", "https://github.com/other/wrong-repo")
    ])
    ws_api = _FakeWsStateAPI(repos_api=repos_api)
    ctx.w = type("W", (), {"repos": repos_api, "workspace": ws_api})()

    with pytest.raises(r.ResetError, match="Refusing to delete Git folder"):
        rd.fix_git_folder_reclone(ctx)
    assert repos_api.deleted_ids == []
    assert repos_api.created == []
    assert ws_api.deleted_paths == []


def test_reclone_deletes_repo_object_reclones_writes_state_and_passes_check(monkeypatch, capsys):
    rd = _load_module("reset_demo", "scripts/reset_demo.py")
    monkeypatch.setattr(rd, "origin_repo_url", lambda: "https://github.com/org/andon-live-lakebase")
    monkeypatch.setenv("BUNDLE_VAR_catalog", "test_catalog")  # the reclone writes the bundle overrides (H3 item 1)

    ctx = rd.Ctx.__new__(rd.Ctx)
    ctx.me = "me@example.com"
    ctx.last_feature_deleted_at = "2026-12-16T22:00:00+00:00"
    repos_api = _FakeReposAPI([
        _FakeRepo(42, "/Users/me@example.com/andon-live-lakebase", "https://github.com/org/andon-live-lakebase.git")
    ])
    ws_api = _FakeWsStateAPI(repos_api=repos_api)
    ctx.w = type("W", (), {"repos": repos_api, "workspace": ws_api})()

    # Before re-clone: state file is missing
    assert rd.check_git_folder_fresh(ctx)

    rd.fix_git_folder_reclone(ctx)

    assert repos_api.deleted_ids == [42]
    assert repos_api.created == [
        ("https://github.com/org/andon-live-lakebase", "gitHub", "/Users/me@example.com/andon-live-lakebase")
    ]
    assert repos_api.updated == [(501, "main")]
    assert ws_api.deleted_paths == []  # never deletes a workspace folder tree by path

    state_path = "/Workspace/Users/me@example.com/.andon-live/git_folder.json"
    assert state_path in ws_api.files
    saved = r.parse_git_folder_state(ws_api.files[state_path])
    assert saved["repo_id"] == 501
    assert saved["ids"]["folder"] == 501
    for rel in r.GIT_FOLDER_STATE_FILES:
        assert rel in saved["ids"] and saved["ids"][rel] is not None
    assert not any(p.endswith(".ipynb") for p in ws_api.status_paths)

    out = capsys.readouterr().out
    assert "id folder: 501" in out and "id AGENTS.md:" in out
    assert rd.check_git_folder_fresh(ctx) == []


def test_find_git_folder_uses_get_status_and_repos_get_when_repos_list_empty():
    rd = _load_module("reset_demo", "scripts/reset_demo.py")
    repo = _FakeRepo(4242, "/Users/me@example.com/andon-live-lakebase", "https://github.com/org/andon-live-lakebase")
    repos_api = _FakeReposAPI([repo])
    ws_api = _FakeWsStateAPI(repos_api=repos_api)
    w = type("W", (), {"repos": repos_api, "workspace": ws_api})()

    assert repos_api.list(path_prefix="/Users/me@example.com") == []
    found = r.find_git_folder(w, "me@example.com")
    assert found is repo

    ctx = rd.Ctx.__new__(rd.Ctx)
    ctx.me = "me@example.com"
    ctx.w = w
    assert ctx.find_git_folder() is repo


def test_find_git_folder_returns_none_when_missing_or_not_a_git_folder():
    class _MissingWs:
        def get_status(self, path):
            raise FileNotFoundError(path)

    class _PlainDirWs:
        def get_status(self, path):
            return type("S", (), {"object_id": 777})()

    repos_api = _FakeReposAPI([])
    assert r.find_git_folder(type("W", (), {"repos": repos_api, "workspace": _MissingWs()})(), "me@example.com") is None
    assert r.find_git_folder(type("W", (), {"repos": repos_api, "workspace": _PlainDirWs()})(), "me@example.com") is None


def test_git_folder_state_files_have_no_ipynb_extension():
    assert "notebooks/pitr_01_bad_update" in r.GIT_FOLDER_STATE_FILES
    assert "notebooks/pitr_02_recover" in r.GIT_FOLDER_STATE_FILES
    assert not any(f.endswith(".ipynb") for f in r.GIT_FOLDER_STATE_FILES)


def test_build_steps_deletes_github_feature_branches_before_recloning_git_folder():
    rd = _load_module("reset_demo", "scripts/reset_demo.py")
    ctx = rd.Ctx.__new__(rd.Ctx)
    names = [step.name for step in rd.build_steps(ctx)]
    idx_feat = names.index("no feat-* branch on GitHub or locally")
    idx_revert = names.index("002 reverted on main")
    idx_reclone = names.index("Git folder freshly cloned")
    idx_head = names.index("Git folder at origin/main")
    assert idx_feat < idx_reclone < idx_head
    assert idx_revert < idx_reclone


# ---- Part 2: CI in its own project (andon-live-ci), shared synth_data ----

def test_resolve_ci_project_defaults_to_andon_live_ci_and_refuses_andon_live(monkeypatch):
    monkeypatch.delenv("ANDON_CI_PROJECT", raising=False)
    assert ci_lib.resolve_ci_project() == "andon-live-ci"
    monkeypatch.setenv("ANDON_CI_PROJECT", "andon-live-ci-2")
    assert ci_lib.resolve_ci_project() == "andon-live-ci-2"
    with pytest.raises(ValueError, match="Refusing to run CI against project 'andon-live'"):
        ci_lib.resolve_ci_project("andon-live")
    monkeypatch.setenv("ANDON_CI_PROJECT", "andon-live")
    with pytest.raises(ValueError, match="Refusing to run CI against project 'andon-live'"):
        ci_lib.resolve_ci_project()


def test_pr_dry_run_cli_refuses_andon_live_for_all_commands(capsys):
    pr = _load_module("pr_dry_run", "scripts/ci/pr_dry_run.py")
    assert pr.main(["ensure-base", "--project", "andon-live"]) == 2
    assert pr.main(["run", "--pr", "5", "--project", "andon-live"]) == 2
    assert pr.main(["delete", "--pr", "5", "--project", "andon-live"]) == 2
    assert "Refusing to run CI against project 'andon-live'" in capsys.readouterr().err


def test_synth_data_is_deterministic_and_matches_baseline_shape():
    rows1 = synth_data.generate_seed_stops()
    rows2 = synth_data.generate_seed_stops()
    assert rows1 == rows2
    assert len(rows1) == 200
    assert sum(1 for row in rows1 if row["status"] == "OPEN") == 6
    assert sum(1 for row in rows1 if row["status"] == "CLOSED") == 194
    assert set(row["station_id"] for row in rows1) <= set(synth_data.station_ids())
    assert set(row["reason_code"] for row in rows1) <= set(synth_data.reason_codes())


def test_seed_ci_dimensions_creates_tables_and_inserts_all_rows():
    executed = []

    class _Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=None):
            executed.append(("execute", sql))

        def executemany(self, sql, rows):
            executed.append(("executemany", sql, list(rows)))

    class _Conn:
        committed = False

        def cursor(self):
            return _Cur()

        def commit(self):
            self.committed = True

    conn = _Conn()
    synth_data.seed_ci_dimensions(conn, log=lambda *_: None)
    assert conn.committed
    many = [e for e in executed if e[0] == "executemany"]
    assert len(many) == 2
    assert len(many[0][2]) == len(synth_data.STATIONS)
    assert len(many[1][2]) == len(synth_data.REASONS)


def test_pr_workflow_runs_ensure_base_before_run():
    text = (ROOT / ".github" / "workflows" / "pr-dry-run.yml").read_text()
    idx_base = text.index("pr_dry_run.py ensure-base")
    idx_run = text.index("pr_dry_run.py run")
    assert idx_base < idx_run


def test_setup_and_readme_document_project_isolation_and_real_acls():
    setup = (ROOT / "docs" / "SETUP.md").read_text()
    for needle in ["andon-live-ci", "CAN_MANAGE", "CAN CREATE", "zero permissions on `andon-live`", "delete-project projects/andon-live-ci"]:
        assert needle in setup, needle
    readme = (ROOT / "README.md").read_text()
    assert "**In real use:**" in readme
    assert "keep production in its own Lakebase project" in readme
    assert "CAN_MANAGE" in readme


# ---- Part 3: UI status fixes, H1 wording fix, and G2 finding 1 (origin/main) ----

def test_branches_page_marks_live_and_parses_with_node():
    html = (ROOT / "app" / "static" / "branches.html").read_text()
    assert "await Andon.ready;" in html
    assert "Andon.markFresh(true)" in html
    assert "Andon.markFresh(false)" in html
    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
        for code in scripts:
            out = subprocess.run([node, "--check", "--input-type=commonjs", "-"], input=code, text=True, capture_output=True)
            assert out.returncode == 0, out.stderr


def test_shell_shows_updated_counter_only_on_board_and_plain_live_elsewhere():
    shell = (ROOT / "app" / "static" / "shell.js").read_text()
    assert 'if (page === "board")' in shell
    assert '$("fresh").textContent = "Live";' in shell


def test_db_docstring_and_h1_notes_reflect_connect_only_catalog_read():
    db_text = (ROOT / "app" / "db.py").read_text()
    assert "Reading pg_catalog needs only CONNECT" in db_text
    if not (ROOT / "private").is_dir():
        pytest.skip("private/ is excluded from the public export")
    h1_notes = (ROOT / "private" / "H1_FIXES.md").read_text()
    assert "so it cannot connect there" not in h1_notes
    assert "CONNECT" in h1_notes


def test_g2_finding_1_compares_against_origin_main_not_local_working_tree(tmp_path, monkeypatch):
    rd = _load_module("reset_demo", "scripts/reset_demo.py")
    git_env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "HOME": str(tmp_path),
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }

    def run_git(cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=git_env).stdout

    origin = tmp_path / "origin.git"
    run_git(tmp_path, "init", "--bare", "-q", str(origin))

    repo = tmp_path / "repo"
    repo.mkdir()
    run_git(repo, "init", "-q", "-b", "main")
    run_git(repo, "remote", "add", "origin", str(origin))
    (repo / "app" / "static").mkdir(parents=True)
    (repo / "migrations").mkdir()
    for rel in rd.COMPARE_FILES:
        (repo / rel).write_bytes(b"origin-main:" + rel.encode())
    (repo / "migrations" / "001_init.sql").write_text("-- 001\n")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "initial")
    run_git(repo, "push", "-q", "-u", "origin", "main")

    # Now switch to a feature branch and dirty the working tree (simulating Claude reviewing a branch).
    run_git(repo, "checkout", "-q", "-b", "fix/local-review")
    (repo / "app" / "app.py").write_bytes(b"local-branch-edit")
    (repo / "migrations" / "002_extra.sql").write_text("-- local extra\n")

    monkeypatch.setattr(rd, "ROOT", repo)
    assert rd._origin_main_bytes("app/app.py") == b"origin-main:app/app.py"
    assert rd._origin_main_dir_names("migrations") == {"001_init.sql"}

    # Deployed bundle matches origin/main -> deployed_problems must report ZERO problems despite dirty working tree.
    base = "/Workspace/Users/me@example.com/.bundle/andon-live/dev/files"

    class _Ws:
        def download(self, path):
            rel = path[len(base) + 1:]
            return io.BytesIO(b"origin-main:" + rel.encode())

        def list(self, path):
            return [type("O", (), {"path": f"{path}/001_init.sql"})()]

    ctx = rd.Ctx.__new__(rd.Ctx)
    ctx.me = "me@example.com"
    ctx._fetched = True
    ctx.w = type("W", (), {"workspace": _Ws()})()
    assert rd.deployed_problems(ctx, "dev") == []


def test_skill_copies_remain_identical():
    a = (ROOT / "skills" / "andon-lakebase-dev" / "SKILL.md").read_text()
    b = (ROOT / ".agents" / "skills" / "andon-lakebase-dev" / "SKILL.md").read_text()
    assert a == b


# --- Git access for fetch, ls-remote and push: always as the repo owner (no token in URLs or logs) ---


def test_github_owner_reads_the_account_from_the_repo_url():
    assert r.github_owner("https://github.com/octo-owner/andon-live-lakebase.git") == "octo-owner"
    assert r.github_owner("git@github.com:octo-owner/andon-live-lakebase.git") == "octo-owner"
    assert r.github_owner("https://github.com/octo-owner_1/andon-live-lakebase") == "octo-owner_1"


@pytest.mark.parametrize("bad", ["", None, "https://gitlab.com/a/b", "https://github.com/onlyowner", "https://github.com/a;rm -rf/b"])
def test_github_owner_refuses_anything_that_is_not_a_github_owner_repo(bad):
    with pytest.raises(ValueError):
        r.github_owner(bad)


def test_git_remote_config_uses_the_owner_helper_and_never_embeds_a_token():
    cfg = r.git_remote_config("https://github.com/octo-owner/andon-live-lakebase.git")
    assert cfg[:2] == ["-c", "credential.helper="]  # clears the default helper first
    helper = cfg[3]
    assert helper.startswith("credential.helper=!")
    assert "gh auth token -u octo-owner" in helper
    assert "https://" not in " ".join(cfg)  # no URL with credentials


# --- Notebook cell comparison & always-reclone on reset --yes ---


def test_notebook_cells_equal_ignores_metadata_and_outputs():
    import json
    a = json.dumps({
        "cells": [
            {"cell_type": "markdown", "source": ["# Title\n"]},
            {"cell_type": "code", "source": ["x = 1\n"], "outputs": []},
        ],
        "metadata": {"databricks": {"env": "v1"}},
    }).encode()
    b = json.dumps({
        "cells": [
            {"cell_type": "markdown", "source": "# Title\n"},
            {"cell_type": "code", "source": ["x = 1\n"], "outputs": [{"text": ["1"]}]},
        ],
        "metadata": {"databricks": {"env": "serverless-v2", "ran_at": "2026-12-17"}},
    }).encode()
    assert r.notebook_cells_equal(a, b)


def test_notebook_cells_equal_catches_source_edit_and_added_cell():
    import json
    base = json.dumps({"cells": [{"cell_type": "code", "source": ["x = 1"]}]}).encode()
    edited = json.dumps({"cells": [{"cell_type": "code", "source": ["x = 2"]}]}).encode()
    extra_cell = json.dumps({
        "cells": [
            {"cell_type": "code", "source": ["x = 1"]},
            {"cell_type": "code", "source": [""]},
        ]
    }).encode()
    assert not r.notebook_cells_equal(base, edited)
    assert not r.notebook_cells_equal(base, extra_cell)


def test_reset_always_reclones_git_folder_step():
    rd = _load_module("reset_demo", "scripts/reset_demo.py")
    ctx = rd.Ctx.__new__(rd.Ctx)
    steps = {s.name: s for s in rd.build_steps(ctx)}
    assert steps["Git folder freshly cloned"].always_fix is True
