"""DEMO ONLY. Put the Andon Live demo back to its starting state, or check that it is there.

Usage (normally through scripts/reset-demo.sh):
  python scripts/reset_demo.py [--profile P]            dry run: print what would change, change nothing
  python scripts/reset_demo.py --yes [--profile P]      do it
  python scripts/reset_demo.py --check [--profile P]    read-only; prints "Starting state OK" or what differs (exit 1)
  python scripts/reset_demo.py --warm [--profile P]     wake both Lakebase computes
  python scripts/reset_demo.py --check-branch feat-x    read-only; prints OK when the Git folder's feat-x equals main
  python scripts/reset_demo.py --check-promotion dev    read-only; STOP when the app predates the last bundle deploy
  python scripts/reset_demo.py --check-feature feat-x   read-only; the feature branch has the new migration's columns, dev and production do not

What the starting state is:
  * repo on main, equal to origin/main; Git folder on main at the same commit; no feat-* branch on GitHub
  * Lakebase has only `dev` and `production` (no feat-ack, recover-*, fb-*, try-*)
  * dev app bound to `dev`; both apps deployed from main
  * 002 not applied on dev or production; no acknowledgement columns
  * the 200 seeded stops (six open) and nothing above id 200
  * each app role: SELECT/INSERT/UPDATE on stops, no DELETE, SELECT on the ledger, EXECUTE on withdraw_stop;
    the dev app role has nothing at all on production

What it never does: reset or delete `dev` or `production`, rewrite git history, or force-push.
002 leaves main through a revert commit. Production changes run as you (stop clean-up, as app_schema_owner)
or as the deployer service principal (the undo, through the migrate job).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import lakebase_conn, migrate_lib, pitr_lib, reset_lib  # noqa: E402

BUNDLE_NAME = "andon-live"
DEFAULT_PROFILE = "DEFAULT"  # pass --profile <name> or set DATABRICKS_PROFILE to use another profile
PROJECT = "andon-live"
TARGETS = {"dev": ("dev", "andon-live-dev"), "prod": ("production", "andon-live")}
GIT_FOLDER_NAME = "andon-live-lakebase"
GIT_FOLDER_STATE_DIR = ".andon-live"
GIT_FOLDER_STATE_FILE = "git_folder.json"
COMPARE_FILES = ["app/app.py", "app/static/board.html", "app/static/operator.html", "app/static/shell.js", "app/static/style.css"]


def sh(cmd: List[str], check: bool = True, cwd: Path = ROOT, env: Optional[dict] = None) -> str:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}\n{p.stdout}{p.stderr}".strip())
    return p.stdout


def git(*args: str) -> str:
    # ROOT is read at call time (not bound as a default), so tests can point the repo somewhere else.
    return sh(["git", *args], cwd=ROOT)


def _git_ok(*args: str) -> bool:
    """True when `git <args>` exits 0. Used for yes/no questions such as `merge-base --is-ancestor`."""
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True).returncode == 0


def catalog_from_env() -> str:
    """The catalog the bundle needs, from BUNDLE_VAR_catalog. databricks.yml has no default for it (a scrub for the public repo)."""
    value = os.environ.get("BUNDLE_VAR_catalog", "")
    if not value:
        raise SystemExit("The bundle needs your catalog. Export BUNDLE_VAR_catalog=<catalog> first "
                         "(the same catalog you passed to scripts/setup.sh).")
    return value


def _origin_main_bytes(rel: str) -> bytes:
    """Read a file's exact bytes from origin/main (G2 finding 1: never compare against the local working tree)."""
    p = subprocess.run(["git", "show", f"origin/main:{rel}"], cwd=ROOT, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"git show origin/main:{rel}\n{p.stderr.decode('utf-8', errors='replace')}".strip())
    return p.stdout


def _origin_main_dir_names(rel_dir: str) -> set[str]:
    """Immediate entry names under `rel_dir` on origin/main (G2 finding 1)."""
    out = git("ls-tree", "--name-only", f"origin/main:{rel_dir}")
    return {line.strip() for line in out.splitlines() if line.strip()}


def origin_repo_url() -> str:
    return reset_lib.normalize_repo_url(sh(["git", "remote", "get-url", "origin"]).strip())


def git_remote(*args: str) -> str:
    """fetch, ls-remote and push: authenticate as the owner of origin (never the active gh account)."""
    return sh(["git", *reset_lib.git_remote_config(origin_repo_url()), *args])


@dataclass
class Step:
    name: str
    check: Callable[[], List[str]]
    fix: Callable[[], None]
    always_fix: bool = False


class Ctx:
    def __init__(self, profile: str):
        from databricks.sdk import WorkspaceClient

        self.profile = profile
        self.w = WorkspaceClient(profile=profile)
        self.me = self.w.current_user.me().user_name
        self._fetched = False
        self.last_feature_deleted_at: Optional[str] = None

    def fetch(self):
        if not self._fetched:
            git_remote("fetch", "origin", "--prune")
            self._fetched = True

    def refetch(self):
        self._fetched = False
        self.fetch()

    def branch_names(self) -> List[str]:
        return sorted(b.name.rsplit("/", 1)[-1] for b in self.w.postgres.list_branches(parent=f"projects/{PROJECT}"))

    def conn(self, branch: str):
        return lakebase_conn.connect(self.w, lakebase_conn.primary_endpoint(self.w, PROJECT, branch))

    def find_git_folder(self):
        return reset_lib.find_git_folder(self.w, self.me, GIT_FOLDER_NAME)

    def git_folder(self):
        r = self.find_git_folder()
        if r is None:
            raise RuntimeError(f"No Git folder at /Workspace/Users/{self.me}/{GIT_FOLDER_NAME}")
        return r

    def deployer_id(self) -> str:
        """The deployer service principal's application ID, looked up by name (like the migrate notebook does).

        A clean checkout has no .databricks/bundle/prod/variable-overrides.json, so the ID cannot come from
        a file. Fails closed: no match or more than one match raises.
        """
        if not getattr(self, "_deployer", None):
            self._deployer = migrate_lib.deployer_application_id(self.w)
        return self._deployer

    def bundle(self, *args: str) -> str:
        env = dict(os.environ)
        # databricks.yml has no default for catalog (a scrub for the public repo), so every bundle command needs it.
        catalog_from_env()
        if "prod" in args:
            # The prod target needs var.deployer_sp for run_as. The environment beats the git-ignored overrides file.
            env["BUNDLE_VAR_deployer_sp"] = self.deployer_id()
        return sh(["databricks", "bundle", *args, "-p", self.profile], env=env)


# ---- checks and fixes -------------------------------------------------------

def check_repo(ctx: Ctx) -> List[str]:
    ctx.fetch()
    problems = []
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    if branch != "main":
        problems.append(f"local repo is on {branch}, not main")
    if git("status", "--porcelain", "--untracked-files=no").strip():
        problems.append("local repo has uncommitted changes")
    local, remote = git("rev-parse", "main").strip(), git("rev-parse", "origin/main").strip()
    if local != remote:
        problems.append(f"local main {local[:7]} differs from origin/main {remote[:7]}")
    return problems


def fix_repo(ctx: Ctx) -> None:
    """Bring a local main that is strictly behind origin/main up to date. Refuse anything else.

    The 12/18 reset failed because the local copy had not pulled a PR merged on GitHub. Fetch was not enough.
    """
    diverged = "local main has diverged from origin/main (or has local changes): fix it by hand"
    ctx.fetch()
    if git("rev-parse", "--abbrev-ref", "HEAD").strip() != "main":
        raise reset_lib.ResetError("the local repo is not on main: check out main by hand, then run the reset again")
    if git("status", "--porcelain", "--untracked-files=no").strip():
        raise reset_lib.ResetError(diverged)
    local, remote = git("rev-parse", "main").strip(), git("rev-parse", "origin/main").strip()
    if local == remote:
        return
    if not _git_ok("merge-base", "--is-ancestor", "main", "origin/main"):
        raise reset_lib.ResetError(diverged)
    print(f"      fast-forwarding main {local[:7]} -> {remote[:7]}")
    git("merge", "--ff-only", "origin/main")


def check_git_folder(ctx: Ctx, with_head: bool) -> List[str]:
    ctx.fetch()
    r = ctx.find_git_folder()
    if r is None:
        return ["Git folder is missing"]
    problems = []
    if r.branch != "main":
        problems.append(f"Git folder is on {r.branch}")
    elif with_head and r.head_commit_id != git("rev-parse", "origin/main").strip():
        problems.append(f"Git folder is at {str(r.head_commit_id)[:7]}, origin/main is {git('rev-parse', 'origin/main').strip()[:7]}")
    return problems


def fix_git_folder(ctx: Ctx):
    ctx.w.repos.update(repo_id=ctx.git_folder().id, branch="main")


# Files Genie Code edits for a feature (the Git folder keeps uncommitted edits across a branch switch),
# and the folders where it adds files.
GIT_FOLDER_EDITED_FILES = COMPARE_FILES + ["tests/test_migrate_lib.py", "tests/test_notebooks_and_bundle.py"]
GIT_FOLDER_ADD_DIRS = ["migrations", "tests/integration"]


def _git_folder_root(ctx: Ctx) -> str:
    return f"/Workspace/Users/{ctx.me}/{GIT_FOLDER_NAME}"


def _state_dir_path(ctx: Ctx) -> str:
    return f"/Workspace/Users/{ctx.me}/{GIT_FOLDER_STATE_DIR}"


def _state_file_path(ctx: Ctx) -> str:
    return f"{_state_dir_path(ctx)}/{GIT_FOLDER_STATE_FILE}"


def _read_git_folder_state(ctx: Ctx) -> Optional[dict]:
    try:
        raw = ctx.w.workspace.download(_state_file_path(ctx)).read()
    except Exception:  # noqa: BLE001
        return None
    return reset_lib.parse_git_folder_state(raw)


def _write_git_folder_state(ctx: Ctx, state: dict) -> None:
    import io

    from databricks.sdk.service.workspace import ImportFormat

    ctx.w.workspace.mkdirs(_state_dir_path(ctx))
    ctx.w.workspace.upload(
        _state_file_path(ctx),
        io.BytesIO(reset_lib.serialize_git_folder_state(state)),
        format=ImportFormat.RAW,
        overwrite=True,
    )


def check_git_folder_fresh(ctx: Ctx) -> List[str]:
    """Verify the workspace Git folder was cloned fresh after stale feat-* branches were deleted.

    A Databricks Git folder keeps its own local branch refs (such as a stale feat-ack) even after the
    remote branch is deleted on GitHub. Switching branches does not clear them; only deleting the repo
    object and re-cloning from GitHub does. This check fails if the workspace state file
    (.andon-live/git_folder.json) is missing, if the Git folder's repo id differs from the recorded id,
    or if the folder was not cloned after the last feat-* branch was deleted.
    """
    r = ctx.find_git_folder()
    state = _read_git_folder_state(ctx)
    deleted_at = getattr(ctx, "last_feature_deleted_at", None)
    return reset_lib.git_folder_fresh_problems(state, None if r is None else r.id, last_feature_deleted_at=deleted_at)


def fix_git_folder_reclone(ctx: Ctx) -> None:
    """Delete only the repo object whose URL matches origin, re-clone from GitHub, check out main, and record ids."""
    expected_url = origin_repo_url()
    repo_path = f"/Users/{ctx.me}/{GIT_FOLDER_NAME}"
    existing = ctx.find_git_folder()
    if existing is not None:
        reset_lib.assert_matching_repo_url(getattr(existing, "url", None), expected_url)
    # Read the catalog before anything is deleted, so a missing value stops the reset with nothing changed.
    catalog = catalog_from_env()
    if existing is not None:
        print(f"      deleting Git folder repo object id={existing.id} ({existing.url})")
        ctx.w.repos.delete(repo_id=existing.id)
    # GIT_CREDENTIAL_ID picks the credential for this clone. Unset keeps the workspace default.
    credential = reset_lib.git_credential_kwargs(os.environ.get("GIT_CREDENTIAL_ID"))
    print(f"      cloning {expected_url} into {repo_path}" + (f" with credential {credential['git_credential_id']}" if credential else ""))
    created = ctx.w.repos.create(url=expected_url, provider="gitHub", path=repo_path, **credential)
    ctx.w.repos.update(repo_id=created.id, branch="main")
    _write_bundle_overrides(ctx, catalog)

    base = _git_folder_root(ctx)
    ids: dict[str, Optional[int]] = {"folder": created.id}
    for rel in reset_lib.GIT_FOLDER_STATE_FILES:
        try:
            ids[rel] = ctx.w.workspace.get_status(f"{base}/{rel}").object_id
        except Exception:  # noqa: BLE001
            ids[rel] = None

    deleted_at = getattr(ctx, "last_feature_deleted_at", None)
    now_dt = datetime.now(timezone.utc)
    if deleted_at:
        del_dt = datetime.fromisoformat(deleted_at.replace("Z", "+00:00"))
        if now_dt <= del_dt:
            now_dt = datetime.fromtimestamp(del_dt.timestamp() + 0.001, tz=timezone.utc)
    cloned_at = now_dt.isoformat()

    state = reset_lib.build_git_folder_state(
        repo_id=created.id,
        url=expected_url,
        path=base,
        cloned_at=cloned_at,
        ids=ids,
        last_feature_deleted_at=deleted_at,
    )
    _write_git_folder_state(ctx, state)
    print(f"      wrote Git folder state to {_state_file_path(ctx)}")
    for label, obj_id in ids.items():
        print(f"      id {label}: {obj_id}")


def _write_bundle_overrides(ctx: Ctx, catalog: str) -> None:
    """Write {"catalog": ...} as the bundle variable override for each target in the Git folder.

    The UI deploy reads this file (the workspace shows "Variable overrides enabled"). The CLI docs do not say so,
    but the 12/18 capture showed the UI reading it. The file is git-ignored, so the Git dialog stays clean.
    """
    import io

    from databricks.sdk.service.workspace import ImportFormat

    root = _git_folder_root(ctx)
    for target in reset_lib.BUNDLE_TARGETS:
        folder = f"{root}/.databricks/bundle/{target}"
        ctx.w.workspace.mkdirs(folder)
        path = f"{folder}/{reset_lib.OVERRIDE_FILE}"
        ctx.w.workspace.upload(path, io.BytesIO(reset_lib.bundle_overrides_bytes(catalog)), format=ImportFormat.RAW, overwrite=True)
        print(f"      wrote {path}")


def check_bundle_overrides(ctx: Ctx) -> List[str]:
    """Each bundle target has its variable-overrides.json in the Git folder."""
    problems = []
    root = _git_folder_root(ctx)
    for target in reset_lib.BUNDLE_TARGETS:
        try:
            ctx.w.workspace.download(reset_lib.bundle_override_path(root, target)).read()
        except Exception:  # noqa: BLE001 - any failure to read means the deploy cannot find it
            problems.append(f"{target}/{reset_lib.OVERRIDE_FILE} missing: UI deploys will fail. "
                            "Run --yes or set catalog under Configure variable overrides")
    return problems


def fix_bundle_overrides(ctx: Ctx) -> None:
    _write_bundle_overrides(ctx, catalog_from_env())


def _git_folder_extras(ctx: Ctx, rel_dir: str) -> List[str]:
    """Names in the Git folder directory that are not in origin/main (files added by an agent)."""
    expected = _origin_main_dir_names(rel_dir)
    remote = {o.path.rsplit("/", 1)[-1] for o in ctx.w.workspace.list(f"{_git_folder_root(ctx)}/{rel_dir}")}
    return sorted(remote - expected)


def _download_git_folder_notebook(ctx: Ctx, rel: str) -> bytes:
    """Export a notebook from the workspace Git folder as Jupyter JSON (Databricks strips .ipynb from the path)."""
    import base64

    from databricks.sdk.service.workspace import ExportFormat

    nb_rel = rel[:-6] if rel.endswith(".ipynb") else rel
    res = ctx.w.workspace.export(f"{_git_folder_root(ctx)}/{nb_rel}", format=ExportFormat.JUPYTER)
    return base64.b64decode(res.content or "")


def check_git_folder_clean(ctx: Ctx) -> List[str]:
    """The Git folder has no leftover edits: tracked files and notebook cells equal origin/main, and no extra files."""
    ctx.fetch()
    problems = []
    base = _git_folder_root(ctx)
    for rel in GIT_FOLDER_EDITED_FILES:
        try:
            remote = ctx.w.workspace.download(f"{base}/{rel}").read()
        except Exception as e:  # noqa: BLE001
            problems.append(f"Git folder: cannot read {rel} ({type(e).__name__})")
            continue
        if remote != _origin_main_bytes(rel):
            problems.append(f"Git folder: {rel} has uncommitted edits")
    for name in sorted(_origin_main_dir_names("notebooks")):
        if not name.endswith(".ipynb"):
            continue
        rel = f"notebooks/{name}"
        try:
            remote = _download_git_folder_notebook(ctx, rel)
        except Exception as e:  # noqa: BLE001
            problems.append(f"Git folder: cannot read {rel} ({type(e).__name__})")
            continue
        if not reset_lib.notebook_cells_equal(remote, _origin_main_bytes(rel)):
            problems.append(f"Git folder: {rel} has uncommitted cell edits")
    for rel_dir in GIT_FOLDER_ADD_DIRS:
        for name in _git_folder_extras(ctx, rel_dir):
            problems.append(f"Git folder: extra file {rel_dir}/{name}")
    return problems


def fix_git_folder_clean(ctx: Ctx):
    """Put the edited files back from origin/main and delete added files. Only the named files and folders, never a tree."""
    import io

    from databricks.sdk.service.workspace import ImportFormat

    ctx.fetch()
    base = _git_folder_root(ctx)
    for rel in GIT_FOLDER_EDITED_FILES:
        expected = _origin_main_bytes(rel)
        try:
            same = ctx.w.workspace.download(f"{base}/{rel}").read() == expected
        except Exception:  # noqa: BLE001
            same = False
        if not same:
            ctx.w.workspace.upload(f"{base}/{rel}", io.BytesIO(expected), format=ImportFormat.RAW, overwrite=True)
    for rel_dir in GIT_FOLDER_ADD_DIRS:
        for name in _git_folder_extras(ctx, rel_dir):
            ctx.w.workspace.delete(f"{base}/{rel_dir}/{name}")


def remote_feature_branches() -> List[str]:
    """Every feat-* head on GitHub that a reset may delete (never main, dev or production)."""
    names = []
    for line in git_remote("ls-remote", "--heads", "origin").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            names.append(parts[1][len("refs/heads/"):])
    return reset_lib.demo_feature_branches(names)


def local_feature_branches() -> List[str]:
    return reset_lib.demo_feature_branches(git("for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def check_remote_branch(ctx: Ctx) -> List[str]:
    """Any feat-* branch on GitHub or in the local repo is a leftover from an earlier run (B1, F1)."""
    problems = [f"{n} exists on GitHub" for n in remote_feature_branches()]
    problems += [f"{n} exists in the local repo" for n in local_feature_branches()]
    return problems


def fix_remote_branch(ctx: Ctx):
    current = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    doomed_remote = remote_feature_branches()
    doomed_local = local_feature_branches()
    if current in set(doomed_remote) | set(doomed_local):
        raise reset_lib.ResetError(f"The local repo is on {current}; check out main first")
    for name in doomed_remote:
        reset_lib.assert_feature_branch(name)
        print(f"      deleting {name} on GitHub")
        git_remote("push", "origin", "--delete", name)
    for name in doomed_local:
        reset_lib.assert_feature_branch(name)
        print(f"      deleting local {name}")
        git("branch", "-D", name)
    if doomed_remote or doomed_local:
        deleted_at = datetime.now(timezone.utc).isoformat()
        ctx.last_feature_deleted_at = deleted_at
        state = _read_git_folder_state(ctx)
        if state is not None:
            state["last_feature_deleted_at"] = deleted_at
            _write_git_folder_state(ctx, state)
    ctx.refetch()


def check_feature_branch(ctx: Ctx, name: str) -> str:
    """`--check-branch feat-x`: the Git folder's copy of the feature branch must be exactly origin/main."""
    reset_lib.assert_feature_branch(name)
    ctx.fetch()
    main_sha = git("rev-parse", "origin/main").strip()
    folder = ctx.git_folder()
    checked_out = folder.branch == name
    return reset_lib.feature_branch_message(name, checked_out, folder.head_commit_id if checked_out else None, main_sha)


def check_promotion(ctx: Ctx, target: str) -> Tuple[bool, str]:
    """`--check-promotion dev|prod`: the app must run code from after the last bundle deploy."""
    app = TARGETS[target][1]
    a = ctx.w.apps.get(app)
    deployment = getattr(a, "active_deployment", None)
    app_at = _as_utc(getattr(deployment, "create_time", None))
    state_path = f"/Workspace/Users/{ctx.me}/.bundle/{BUNDLE_NAME}/{target}/state/resources.json"
    try:
        bundle_at = _as_utc(ctx.w.workspace.get_status(state_path).modified_at)
    except Exception:  # noqa: BLE001 - no state file yet means the bundle was never deployed here
        bundle_at = None
    return reset_lib.promotion_message(app, app_at, bundle_at)


def check_feature(ctx: Ctx, name: str) -> Tuple[List[str], List[str]]:
    """`--check-feature NAME`: read-only. Returns (new columns, problems).

    The new columns are the ADD COLUMN names in the migration(s) the Git folder has that origin/main lacks.
    The feature branch must have them; dev and production must not. Each database read runs in a READ ONLY transaction.
    """
    reset_lib.assert_feature_branch(name)
    ctx.fetch()
    folder = ctx.git_folder()
    problems = []
    if folder.branch != name:
        problems.append(f"the Git folder is on {folder.branch}, not {name}: switch it to {name} first")
    root = _git_folder_root(ctx)
    expected: List[str] = []
    for fname in _git_folder_extras(ctx, "migrations"):
        sql = ctx.w.workspace.download(f"{root}/migrations/{fname}").read().decode("utf-8")
        try:
            cols = reset_lib.added_columns(sql)
        except reset_lib.ResetError as e:
            problems.append(f"{fname}: {e}")
            continue
        expected += [c for c in cols if c not in expected]
    present: dict = {}
    for branch in (name, *reset_lib.FEATURE_CHECK_BRANCHES):
        conn = ctx.conn(branch)
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                # pg_attribute (not information_schema): it lists every column, even for roles without table privileges.
                cur.execute("SELECT attname FROM pg_attribute WHERE attrelid = 'andon.line_stops'::regclass "
                            "AND attnum > 0 AND NOT attisdropped")
                present[branch] = [row[0] for row in cur.fetchall()]
            conn.rollback()
        finally:
            conn.close()
    problems += reset_lib.feature_schema_problems(name, expected, present)
    return expected, problems


def run_feature_check(ctx: Ctx, name: str) -> int:
    expected, problems = check_feature(ctx, name)
    if not problems:
        print(f"ok   {name} has {', '.join(expected)}; dev and production do not")
        return 0
    for p in problems:
        print(f"FAIL {p}")
    return 1


def check_skill_drift(ctx: Ctx) -> Tuple[List[str], List[str]]:
    """Read-only: the installed skill in your user folder must equal skills/<skill>/SKILL.md byte for byte.

    Returns (problems, warnings). The workspace-wide copy is only a warning: the precedence between the two copies is
    not documented, and you may not be a workspace admin.
    """
    problems: List[str] = []
    warnings: List[str] = []
    install = "scripts/install-skills.sh -p <profile>"
    for skill_dir in sorted(p for p in (ROOT / "skills").iterdir() if p.is_dir()):
        skill = skill_dir.name
        repo_bytes = (skill_dir / "SKILL.md").read_bytes()
        user_path = f"/Workspace/Users/{ctx.me}/.assistant/skills/{skill}/SKILL.md"
        problems += reset_lib.skill_drift_problems(skill, repo_bytes, _read_workspace_file(ctx, user_path), install)
        ws_bytes = _read_workspace_file(ctx, f"/Workspace/.assistant/skills/{skill}/SKILL.md")
        if ws_bytes is not None and ws_bytes != repo_bytes:
            warnings.append(f"{skill}: the workspace-wide copy differs from skills/{skill}/SKILL.md (warning only)")
    return problems, warnings


def _read_workspace_file(ctx: Ctx, path: str) -> Optional[bytes]:
    try:
        return ctx.w.workspace.download(path).read()
    except Exception:  # noqa: BLE001 - a missing file means "not installed"
        return None


def _as_utc(value) -> Optional[datetime]:
    """The SDK returns either a datetime, an ISO string, or epoch milliseconds. Return an aware UTC datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def check_lakebase_branches(ctx: Ctx) -> List[str]:
    extra = reset_lib.branches_to_delete(ctx.branch_names())
    others = [n for n in ctx.branch_names() if n not in reset_lib.PROTECTED_BRANCHES and n not in extra]
    problems = [f"Lakebase branch {n}" for n in extra]
    problems += [f"unexpected Lakebase branch {n} (not a demo name; left alone)" for n in others]
    return problems


def fix_lakebase_branches(ctx: Ctx):
    for name in reset_lib.branches_to_delete(ctx.branch_names()):
        reset_lib.assert_deletable(name)
        print(f"      deleting Lakebase branch {name}")
        ctx.w.postgres.delete_branch(name=migrate_lib.branch_resource(PROJECT, name)).wait()


def check_dev_binding(ctx: Ctx) -> List[str]:
    bound = pitr_lib.bound_branch(ctx.w)
    return [] if bound == "dev" else [f"{migrate_lib.DEV_APP} is bound to {bound}"]


def fix_dev_binding(ctx: Ctx):
    pitr_lib.return_to_dev(ctx.w)


def check_revert(ctx: Ctx) -> List[str]:
    ctx.fetch()
    hero = reset_lib.hero_commit_to_revert(lambda c: sh(c, cwd=ROOT))
    return [] if hero is None else [f"{reset_lib.HERO_MIGRATION} is on main (added by {hero[0][:7]})"]


def fix_revert(ctx: Ctx):
    ctx.fetch()
    behind = git("rev-list", "main..origin/main").split()
    if behind:
        git("merge", "--ff-only", "origin/main")
    run = lambda c: sh(c, cwd=ROOT)  # noqa: E731
    reset_lib.assert_safe_to_push_main(run)
    hero = reset_lib.hero_commit_to_revert(run)
    if hero is None:
        return
    sha, is_merge = hero
    print(f"      reverting {sha[:7]} ({'merge' if is_merge else 'single'} commit) on main")
    git(*reset_lib.revert_command(sha, is_merge)[1:])
    git_remote("push", "origin", "main")
    ctx.refetch()


def deployed_problems(ctx: Ctx, target: str) -> List[str]:
    """Compare the app files and migrations folder deployed by the bundle with origin/main (G2 finding 1)."""
    ctx.fetch()
    base = f"/Workspace/Users/{ctx.me}/.bundle/andon-live/{target}/files"
    problems = []
    try:
        for rel in COMPARE_FILES:
            expected = _origin_main_bytes(rel)
            remote = ctx.w.workspace.download(f"{base}/{rel}").read()
            if expected != remote:
                problems.append(f"{target}: deployed {rel} differs from origin/main")
        remote_migs = sorted(o.path.rsplit("/", 1)[-1] for o in ctx.w.workspace.list(f"{base}/migrations"))
    except Exception as e:  # noqa: BLE001
        return [f"{target}: cannot read the deployed bundle ({type(e).__name__}); deploy it"]
    expected_migs = sorted(n for n in _origin_main_dir_names("migrations") if n.endswith(".sql"))
    if remote_migs != expected_migs:
        problems.append(f"{target}: deployed migrations {remote_migs}, origin/main has {expected_migs}")
    return problems


def check_apps(ctx: Ctx) -> List[str]:
    problems = []
    for _, app in TARGETS.values():
        a = ctx.w.apps.get(app)
        state = str(getattr(getattr(a, "app_status", None), "state", ""))
        if "RUNNING" not in state:
            problems.append(f"{app} app state is {state or 'unknown'}")
    return problems


def fix_deploy(ctx: Ctx, target: str):
    reset_lib.assert_safe_to_push_main(lambda c: sh(c, cwd=ROOT))  # deploy only a clean main
    print(f"      bundle deploy -t {target}")
    ctx.bundle("deploy", "-t", target)
    print(f"      bundle run andon_live -t {target}")
    ctx.bundle("run", "andon_live", "-t", target)


def check_undo(ctx: Ctx, target: str) -> List[str]:
    branch = TARGETS[target][0]
    conn = ctx.conn(branch)
    try:
        return [f"{branch}: {p}" for p in reset_lib.ledger_problems(reset_lib.ledger_state(conn))]
    finally:
        conn.close()


def fix_undo(ctx: Ctx, target: str):
    params = "mode=reset" + (",confirm_prod=yes" if target == "prod" else "")
    print(f"      migrate job, {params}, target {target}")
    ctx.bundle("run", "migrate", "-t", target, "--params", params)


def check_stops(ctx: Ctx, target: str) -> List[str]:
    branch = TARGETS[target][0]
    conn = ctx.conn(branch)
    try:
        return [f"{branch}: {p}" for p in reset_lib.stop_problems(reset_lib.stop_state(conn))]
    finally:
        conn.close()


def fix_stops(ctx: Ctx, target: str):
    conn = ctx.conn(TARGETS[target][0])
    try:
        reset_lib.restore_stops(conn)
        reset_lib.refresh_times(conn)
    finally:
        conn.close()


PRIVS = [
    ("SELECT", "has_table_privilege(%s, 'andon.line_stops', 'SELECT')", True),
    ("INSERT", "has_table_privilege(%s, 'andon.line_stops', 'INSERT')", True),
    ("UPDATE", "has_table_privilege(%s, 'andon.line_stops', 'UPDATE')", True),
    ("DELETE", "has_table_privilege(%s, 'andon.line_stops', 'DELETE')", False),
    ("ledger SELECT", "has_table_privilege(%s, 'andon.schema_migrations', 'SELECT')", True),
    ("withdraw_stop EXECUTE", "has_function_privilege(%s, 'andon.withdraw_stop(bigint)', 'EXECUTE')", True),
]


def check_grants(ctx: Ctx, target: str) -> List[str]:
    branch, app = TARGETS[target]
    conn = ctx.conn(branch)
    problems = []
    try:
        def role_exists(role):
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
                return cur.fetchone() is not None

        def has(expr, role):
            with conn.cursor() as cur:
                cur.execute(f"SELECT {expr}", (role,))
                return bool(cur.fetchone()[0])

        role = ctx.w.apps.get(app).service_principal_client_id
        if not role_exists(role):
            problems.append(f"{branch}: app role of {app} does not exist")
        else:
            for label, expr, want in PRIVS:
                if has(expr, role) != want:
                    problems.append(f"{branch}: {app} {label} should be {want}")
        if branch == "production":
            dev_role = ctx.w.apps.get(migrate_lib.DEV_APP).service_principal_client_id
            if role_exists(dev_role):
                for label, expr, _ in PRIVS:
                    if has(expr, dev_role):
                        problems.append(f"production: dev app role can {label} (must be nothing)")
        conn.rollback()
    finally:
        conn.close()
    return problems


def fix_grants(ctx: Ctx, target: str):
    if target == "dev":
        pitr_lib.regrant_dev_app(ctx.w, "dev")
    else:
        print("      migrate job (apply), target prod")
        ctx.bundle("run", "migrate", "-t", "prod", "--params", "confirm_prod=yes")


def warm(ctx: Ctx):
    for branch, _ in TARGETS.values():
        t = time.time()
        conn = ctx.conn(branch)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            conn.rollback()
        finally:
            conn.close()
        print(f"warm: {branch} answered in {time.time() - t:.1f} s")


def _db(check: Callable[[], List[str]]) -> Callable[[], List[str]]:
    """B5: a database check gets 3 tries, each with a new connection (so a new token), before it fails."""
    return lambda: reset_lib.with_retries(check, attempts=3, sleep=time.sleep)


def build_steps(ctx: Ctx) -> List[Step]:
    s: List[Step] = []
    s.append(Step("dev app bound to dev (and recover-* deleted)", lambda: check_dev_binding(ctx), lambda: fix_dev_binding(ctx)))
    s.append(Step("no feat-ack in Lakebase (and no try-*, fb-*)", lambda: check_lakebase_branches(ctx), lambda: fix_lakebase_branches(ctx)))
    # Delete GitHub feat-* branches BEFORE re-cloning the Git folder so the fresh clone never fetches stale feat-* refs.
    s.append(Step("no feat-* branch on GitHub or locally", lambda: check_remote_branch(ctx), lambda: fix_remote_branch(ctx)))
    # Fast-forward local main to origin/main BEFORE checking whether 002 is on main, so a merged PR on origin is seen in one pass.
    s.append(Step("repo equals origin/main", lambda: check_repo(ctx), lambda: fix_repo(ctx)))
    s.append(Step("002 reverted on main", lambda: check_revert(ctx), lambda: fix_revert(ctx)))
    s.append(Step("Git folder freshly cloned", lambda: check_git_folder_fresh(ctx), lambda: fix_git_folder_reclone(ctx), always_fix=True))
    s.append(Step("Git folder has bundle variable overrides", lambda: check_bundle_overrides(ctx), lambda: fix_bundle_overrides(ctx)))
    s.append(Step("Git folder at origin/main", lambda: check_git_folder(ctx, True), lambda: fix_git_folder(ctx)))
    s.append(Step("Git folder has no leftover edits", lambda: check_git_folder_clean(ctx), lambda: fix_git_folder_clean(ctx)))
    for t in ("dev", "prod"):
        s.append(Step(f"{t}: apps deployed from main", lambda t=t: deployed_problems(ctx, t), lambda t=t: fix_deploy(ctx, t)))
    for t in ("dev", "prod"):
        s.append(Step(f"{t}: 002 undone, ledger at 001", _db(lambda t=t: check_undo(ctx, t)), lambda t=t: fix_undo(ctx, t)))
    for t in ("dev", "prod"):
        s.append(Step(f"{t}: seeded stops only", _db(lambda t=t: check_stops(ctx, t)), lambda t=t: fix_stops(ctx, t)))
    for t in ("dev", "prod"):
        s.append(Step(f"{t}: app role grants", _db(lambda t=t: check_grants(ctx, t)), lambda t=t: fix_grants(ctx, t)))
    s.append(Step("apps running", lambda: check_apps(ctx), lambda: None))
    return s


def run_check(ctx: Ctx, include_promotion: bool = False, include_skills: bool = False) -> int:
    bad = 0
    for step in build_steps(ctx):
        problems = step.check()
        print(f"{'ok  ' if not problems else 'FAIL'} {step.name}")
        for p in problems:
            print(f"       - {p}")
        bad += bool(problems)
    if include_promotion:
        # B2: an app can be older than the last bundle deploy when the Deploy click was missed.
        for t in ("dev", "prod"):
            ok, line = check_promotion(ctx, t)
            print(f"{'ok  ' if ok else 'FAIL'} {t}: {line}")
            bad += not ok
    if include_skills:
        # The installed Genie Code skills must match the repo. Only --check asks for this (read-only).
        problems, warnings = check_skill_drift(ctx)
        print(f"{'ok  ' if not problems else 'FAIL'} installed Genie Code skills match skills/")
        for p in problems:
            print(f"       - {p}")
        for w in warnings:
            print(f"warn  {w}")
        bad += bool(problems)
    print("Starting state OK" if not bad else f"Starting state NOT OK ({bad} checks failed)")
    return 1 if bad else 0


def run_reset(ctx: Ctx, execute: bool) -> int:
    started = time.time()
    for step in build_steps(ctx):
        problems = step.check()
        if not problems and not step.always_fix:
            print(f"ok    {step.name}")
            continue
        label = "FIX  " if execute else "WOULD"
        print(f"{label} {step.name}")
        for p in problems:
            print(f"       - {p}")
        if not problems and step.always_fix:
            print("       - refreshing for a clean workspace copy")
        if not execute:
            continue
        try:
            step.fix()
        except reset_lib.ResetError as e:
            print(f"STOP {step.name}: {e}")
            return 1
        after = step.check()
        if after:
            print(f"FAILED {step.name}: still " + "; ".join(after))
            return 1
    if execute:
        warm(ctx)
        print(f"reset finished in {time.time() - started:.0f} s")
        return run_check(ctx)
    print("dry run: nothing was changed. Run with --yes to apply.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default=os.environ.get("DATABRICKS_PROFILE", DEFAULT_PROFILE))
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--yes", action="store_true", help="apply the reset")
    mode.add_argument("--check", action="store_true", help="read-only: verify the starting state")
    mode.add_argument("--warm", action="store_true", help="wake both Lakebase computes")
    mode.add_argument("--check-branch", metavar="NAME", help="read-only: the Git folder's feat-NAME must equal main")
    mode.add_argument("--check-promotion", metavar="TARGET", choices=sorted(TARGETS), help="read-only: the app must run code from after the last bundle deploy")
    mode.add_argument("--remove", metavar="CATALOG", help="delete everything setup made (same as setup/06 mode=remove); pass your catalog")
    ap.add_argument("--source-schema", default="andon_demo", help="with --remove: the source schema (default andon_demo)")
    mode.add_argument("--check-feature", metavar="NAME", help="read-only: the feature branch has the new migration's columns; dev and production do not")
    args = ap.parse_args(argv)
    try:
        # B6: the first call of every mode is an authenticated one. An expired login stops here, before anything runs.
        ctx = Ctx(args.profile)
    except Exception as e:  # noqa: BLE001
        print(f"Log in first: databricks auth login --profile {args.profile}")
        print(f"       ({type(e).__name__}: the workspace did not accept the saved login)")
        return 2
    if args.warm:
        warm(ctx)
        return 0
    if args.remove:
        from andon_lakebase import setup_lib

        for item in setup_lib.remove_everything(ctx.w, args.remove, args.source_schema, ctx.me, ROOT):
            print(f"ok: deleted {item}")
        print("Removed. Still yours to delete by hand: the Git folder, its Git credential, the andon-live-deployer service principal.")
        return 0
    if args.check:
        return run_check(ctx, include_promotion=True, include_skills=True)
    if args.check_feature:
        try:
            return run_feature_check(ctx, args.check_feature)
        except reset_lib.ResetError as e:
            print(f"STOP: {e}")
            return 2
    if args.check_branch:
        try:
            line = check_feature_branch(ctx, args.check_branch)
        except reset_lib.ResetError as e:
            print(f"STOP: {e}")
            return 2
        print(line)
        return 0 if line.startswith("OK") else 1
    if args.check_promotion:
        ok, line = check_promotion(ctx, args.check_promotion)
        print(line)
        return 0 if ok else 1
    return run_reset(ctx, execute=args.yes)


if __name__ == "__main__":
    sys.exit(main())
