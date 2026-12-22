"""Demo reset logic: which branches may be deleted, the stop baseline, and the git revert of 002.

DEMO ONLY. Real projects never reset like this. Kept free of network imports so it can be
unit tested with fakes. The orchestrator is scripts/reset_demo.py (wrapper: scripts/reset-demo.sh).

Safety rules that the tests pin down:
  * Only branches named exactly feat-ack, recover-HHMM, fb-<name> or try-<n> are ever deleted.
    `dev` and `production` are never deleted, reset or repointed from here.
  * Git history is never rewritten: 002 is removed from main with a revert commit.
  * The app role never gets DELETE. Stop clean-up runs as the signed-in person, as app_schema_owner.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

PROTECTED_BRANCHES = frozenset({"dev", "production"})
_RESETTABLE_RE = re.compile(r"^(feat-ack|recover-\d{4}|fb-[a-z0-9-]+|try-\d+)$")
# Git feature branches: every feat-* name (a stale feat-ack can make the agent skip writing the app code).
_FEATURE_GIT_RE = re.compile(r"^feat-[a-z0-9-]+$")

# The seeded stops. Ids 1..200 are the baseline. Everything above 200 is created by a demo run.
BASELINE_MAX_ID = 200
# The six open stops at the start (stop_id -> station_id, reason_code). Closing one of them during
# a run, or the point-in-time recovery bad update, changes them, so the reset puts them back.
BASELINE_OPEN: Dict[int, Tuple[str, str]] = {
    195: ("GA-03", "QUAL-HOLD"),
    196: ("BS-01", "MECH-ROBOT"),
    197: ("BS-01", "MECH-ROBOT"),
    198: ("BS-01", "MECH-JAM"),
    199: ("BS-04", "QUAL-HOLD"),
    200: ("BS-01", "MECH-JAM"),
}
BASELINE_COUNTS = {"OPEN": 6, "CLOSED": 194}
# md5 over the 200 baseline rows (id, station, reason, status, and raised_at / closed_at measured from the
# newest baseline raised_at), same on dev and production. Relative times, so refresh_times() keeps it stable.
BASELINE_FINGERPRINT = "9c4e1137edf63c1859c8f3949408ff8f"
# The six open seed stops are 72 seconds apart (re-spaced 2026-12-07 so the board shows them all inside the
# 15-minute target), and the newest is 1 minute old after a refresh. Older than this, the board shows days-old
# stops in a live demo, so the reset shifts every baseline row forward (refresh_times).
FRESH_MAX_AGE_MIN = 60

FINGERPRINT_SQL = (
    "SELECT md5(string_agg(concat_ws('|', stop_id, station_id, reason_code, status, "
    "extract(epoch FROM raised_at - a.t)::text, coalesce(extract(epoch FROM closed_at - a.t)::text, '')), ';' ORDER BY stop_id)) "
    f"FROM andon.line_stops, (SELECT max(raised_at) AS t FROM andon.line_stops WHERE stop_id <= {BASELINE_MAX_ID}) a "
    f"WHERE stop_id <= {BASELINE_MAX_ID}"
)
AGE_SQL = (
    "SELECT round(extract(epoch FROM now() - max(raised_at)) / 60) FROM andon.line_stops "
    f"WHERE stop_id <= {BASELINE_MAX_ID} AND status = 'OPEN'"
)

HERO_MIGRATION = "migrations/002_ack.sql"
OWNER_ROLE = "app_schema_owner"


class ResetError(RuntimeError):
    """A reset step cannot run safely."""


# ---- branches ---------------------------------------------------------------

def is_resettable_branch(name: str) -> bool:
    """True only for the exact names the demo creates. Never dev or production."""
    return name not in PROTECTED_BRANCHES and bool(_RESETTABLE_RE.match(name or ""))


def branches_to_delete(names: Iterable[str]) -> List[str]:
    return sorted(n for n in names if is_resettable_branch(n))


def assert_deletable(name: str) -> str:
    if not is_resettable_branch(name):
        raise ResetError(f"Refusing to delete branch {name!r}: not a demo branch name")
    return name


# ---- git feature branches (GitHub and the local repo) ---------------------------

def is_feature_branch(name: str) -> bool:
    """True for feat-<something>. Never main, dev or production."""
    return name not in PROTECTED_BRANCHES and name != "main" and bool(_FEATURE_GIT_RE.match(name or ""))


def demo_feature_branches(names: Iterable[str]) -> List[str]:
    """The feature branches a reset may delete, sorted. Anything else in the list is left alone."""
    return sorted(n for n in names if is_feature_branch(n))


def assert_feature_branch(name: str) -> str:
    if not is_feature_branch(name):
        raise ResetError(f"{name!r} is not a feature branch name (expected feat-<name>)")
    return name


def feature_branch_message(name: str, checked_out: bool, branch_sha: Optional[str], main_sha: str) -> str:
    """One line for `--check-branch`: OK when the feature branch is exactly main, STOP otherwise."""
    if not checked_out or not branch_sha:
        return f"STOP: {name} is not checked out in the Git folder; create it from main and check it out"
    if branch_sha == main_sha:
        return f"OK: {name} = main ({main_sha[:7]})"
    return f"STOP: {name} is at {branch_sha[:7]}, main is at {main_sha[:7]}; delete the branch and create it again"


# ---- Git folder fresh re-clone (clears stale local branches in the Git folder) ----

def git_credential_kwargs(value: Optional[str]) -> dict:
    """Keyword arguments for repos.create: the Git credential to clone with, or none to keep the workspace default.

    Empty or unset means "use the workspace default". A value must be the numeric credential id from
    `databricks git-credentials list`; anything else is refused before any API call.
    """
    if value is None or not value.strip():
        return {}
    text = value.strip()
    if not text.isdigit():
        raise ValueError(f"GIT_CREDENTIAL_ID must be the numeric credential id from `databricks git-credentials list`, not {text!r}")
    return {"git_credential_id": int(text)}


GIT_FOLDER_STATE_FILES = (
    "AGENTS.md",
    "skills",
    "databricks.yml",
    "notebooks/pitr_01_bad_update",
    "notebooks/pitr_02_recover",
)


def find_git_folder(w, me: str, folder_name: str = "andon-live-lakebase"):
    """Look up the workspace Git folder via workspace.get_status -> object_id -> repos.get.

    `repos.list` can return nothing for a newly cloned Git folder (even minutes later), while
    `workspace.get_status("/Workspace/Users/<me>/<folder>")` returns the repo's `object_id`
    immediately and `repos.get(repo_id=...)` returns path, branch, head_commit_id and url.
    Returns None if the path does not exist or is not a Git folder.
    """
    ws_path = f"/Workspace/Users/{me}/{folder_name}"
    try:
        status = w.workspace.get_status(ws_path)
    except Exception:  # noqa: BLE001
        return None
    obj_id = getattr(status, "object_id", None)
    if obj_id is None:
        return None
    try:
        return w.repos.get(repo_id=obj_id)
    except Exception:  # noqa: BLE001
        return None


_GITHUB_OWNER_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def github_owner(url: Optional[str]) -> str:
    """The GitHub account (owner) that a repo URL belongs to: https://github.com/<owner>/<repo>."""
    m = re.match(r"^https://github\.com/([^/]+)/[^/]+$", normalize_repo_url(url))
    if not m or not _GITHUB_OWNER_RE.match(m.group(1)):
        raise ValueError(f"not a GitHub repo URL with an owner: {url!r}")
    return m.group(1)


def git_remote_config(url: Optional[str]) -> List[str]:
    """`git -c` arguments that make fetch, ls-remote and push authenticate as the repo's owner.

    The default helper (macOS keychain) uses whichever gh account is active, which may not be able to see
    the repo. This helper asks `gh` for the owner's token at the moment git needs it. The token goes straight
    to git over stdin: it is never written to a URL, a file, or a log.
    """
    owner = github_owner(url)
    helper = f"!f() {{ echo username={owner}; echo password=$(gh auth token -u {owner}); }}; f"
    return ["-c", "credential.helper=", "-c", f"credential.helper={helper}"]


def notebook_cells_equal(raw_a: bytes, raw_b: bytes) -> bool:
    """Compare two Jupyter notebooks by cell types and source text, ignoring Databricks runtime metadata and outputs.

    Catches edited cell source as well as added, removed, or reordered cells. Falls back to byte equality
    if either input is not valid notebook JSON.
    """
    try:
        nb_a = json.loads(raw_a.decode("utf-8"))
        nb_b = json.loads(raw_b.decode("utf-8"))
        if not isinstance(nb_a, dict) or not isinstance(nb_b, dict):
            return raw_a == raw_b
    except (UnicodeDecodeError, json.JSONDecodeError):
        return raw_a == raw_b

    def _cells(nb: dict) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        for cell in nb.get("cells", []):
            src = cell.get("source", "")
            text = "".join(src) if isinstance(src, list) else str(src)
            out.append((str(cell.get("cell_type", "")), text))
        return out

    return _cells(nb_a) == _cells(nb_b)


def normalize_repo_url(url: Optional[str]) -> str:
    """Normalize a GitHub repo URL (SSH or HTTPS, with or without .git or trailing /) for exact comparison."""
    s = (url or "").strip()
    if not s:
        return ""
    if s.startswith("git@github.com:"):
        s = "https://github.com/" + s[len("git@github.com:"):]
    s = s.rstrip("/")
    if s.endswith(".git"):
        s = s[:-4]
    if "://" in s:
        scheme, rest = s.split("://", 1)
        host, *tail = rest.split("/", 1)
        host = host.split("@")[-1]  # never keep a username or token that was embedded in the URL
        s = f"{scheme.lower()}://{host.lower()}" + (f"/{tail[0]}" if tail else "")
    return s


def assert_matching_repo_url(folder_url: Optional[str], expected_url: str) -> str:
    """Exact-URL guard before deleting a Databricks Git folder. Refuses if URLs do not match."""
    norm_actual = normalize_repo_url(folder_url)
    norm_expected = normalize_repo_url(expected_url)
    if not norm_actual or not norm_expected or norm_actual != norm_expected:
        raise ResetError(
            f"Refusing to delete Git folder: url {folder_url!r} does not match expected {expected_url!r}"
        )
    return norm_expected


def _parse_utc(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def build_git_folder_state(
    *,
    repo_id: int,
    url: str,
    path: str,
    cloned_at: str,
    ids: Dict[str, Optional[int]],
    last_feature_deleted_at: Optional[str] = None,
) -> dict:
    """Build the workspace state payload written after re-cloning the Git folder."""
    return {
        "repo_id": repo_id,
        "url": normalize_repo_url(url),
        "path": path,
        "cloned_at": cloned_at,
        "last_feature_deleted_at": last_feature_deleted_at,
        "ids": dict(ids),
    }


def serialize_git_folder_state(state: dict) -> bytes:
    return (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8")


def parse_git_folder_state(raw: bytes) -> Optional[dict]:
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def git_folder_fresh_problems(
    state: Optional[dict],
    actual_repo_id: Optional[int],
    last_feature_deleted_at: Optional[str] = None,
) -> List[str]:
    """Check whether the workspace Git folder was cloned fresh after stale feat-* branches were deleted.

    A Databricks Git folder retains local branch refs even after remote feat-* branches are deleted on GitHub.
    The only way to clear those local refs is to delete the repo object and re-clone it from GitHub.
    This check fails when:
      1. The workspace state file (.andon-live/git_folder.json) is missing or unreadable.
      2. The Git folder itself is missing or its repo_id differs from the recorded repo_id.
      3. The folder was not cloned strictly after the last feat-* branch deletion timestamp.
    """
    if actual_repo_id is None:
        return ["Git folder is missing (re-clone from GitHub)"]
    if state is None:
        return ["Git folder state file is missing (re-clone to clear stale local branches)"]
    if state.get("repo_id") != actual_repo_id:
        return [
            f"Git folder repo id {actual_repo_id} differs from recorded {state.get('repo_id')} (re-clone to refresh)"
        ]
    cloned_at = _parse_utc(state.get("cloned_at"))
    if cloned_at is None:
        return ["Git folder state file has no cloned_at timestamp"]
    deleted_raw = last_feature_deleted_at or state.get("last_feature_deleted_at")
    deleted_at = _parse_utc(deleted_raw)
    if deleted_at is not None and cloned_at <= deleted_at:
        return [
            f"Git folder was cloned at {state.get('cloned_at')}, not after the last feat-* branch was deleted ({deleted_raw})"
        ]
    return []


# ---- apps and the last bundle deploy (the missed Deploy click, B2) ----------------

def promotion_message(app: str, app_deployed_at, bundle_deployed_at) -> Tuple[bool, str]:
    """Compare the app's active deployment time with the last bundle deploy.

    The bundle uploads files and the job, but the app keeps the old code until someone clicks Deploy.
    Returns (ok, message). Both times must be timezone-aware datetimes, or None when unknown.
    """
    if app_deployed_at is None or bundle_deployed_at is None:
        return False, f"UNKNOWN: cannot compare {app} with the last bundle deploy; check the app's Deploy time by hand"
    if app_deployed_at < bundle_deployed_at:
        return False, f"STOP: {app} runs code from before the last bundle deploy; open the app and click Deploy"
    return True, f"OK: {app} was deployed after the last bundle deploy"


# ---- retries for database checks ------------------------------------------------

def with_retries(fn: Callable, attempts: int = 3, backoff_s: Tuple[float, ...] = (2.0, 4.0),
                 sleep: Callable[[float], None] = lambda s: None, log: Callable = print):
    """Run fn up to `attempts` times. Each call opens a new connection (a fresh OAuth token).

    Only ordinary failures are retried. A ResetError is a refusal, not a flaky network, so it is raised at once.
    After the last attempt the real error is raised.
    """
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    last: Optional[BaseException] = None
    for i in range(attempts):
        try:
            return fn()
        except ResetError:
            raise
        except Exception as e:  # noqa: BLE001 - a dropped connection can be any driver error
            last = e
            if i + 1 < attempts:
                wait = backoff_s[min(i, len(backoff_s) - 1)]
                log(f"      check failed ({type(e).__name__}); retrying in {wait:.0f} s with a new token ({i + 2}/{attempts})")
                sleep(wait)
    assert last is not None
    raise last


# ---- stops ------------------------------------------------------------------

def stop_state(conn) -> dict:
    """Read-only snapshot used by --check and by the reset to decide what is needed."""
    with conn.cursor() as cur:
        cur.execute("SELECT status, count(*) FROM andon.line_stops WHERE stop_id <= %s GROUP BY status", (BASELINE_MAX_ID,))
        counts = {r[0]: int(r[1]) for r in cur.fetchall()}
        cur.execute("SELECT count(*) FROM andon.line_stops WHERE stop_id > %s", (BASELINE_MAX_ID,))
        extra = int(cur.fetchone()[0])
        cur.execute(FINGERPRINT_SQL)
        fingerprint = cur.fetchone()[0]
        cur.execute(AGE_SQL)
        age = cur.fetchone()[0]
    conn.rollback()
    return {"counts": counts, "extra": extra, "fingerprint": fingerprint,
            "newest_open_age_min": None if age is None else int(age)}


def stop_problems(state: dict) -> List[str]:
    problems = []
    if state["extra"]:
        problems.append(f"{state['extra']} stops above id {BASELINE_MAX_ID}")
    if state["counts"] != BASELINE_COUNTS:
        problems.append(f"baseline stop counts {state['counts']} (want {BASELINE_COUNTS})")
    if state["fingerprint"] != BASELINE_FINGERPRINT:
        problems.append("baseline stop rows differ from the seeded rows")
    age = state.get("newest_open_age_min")
    if age is not None and age > FRESH_MAX_AGE_MIN:
        problems.append(f"seed stop times are stale (newest open stop is {age} min old, want <= {FRESH_MAX_AGE_MIN})")
    return problems


REFRESH_SQL = (
    "UPDATE andon.line_stops SET raised_at = raised_at + d.delta, closed_at = closed_at + d.delta "
    "FROM (SELECT now() - interval '1 minute' - max(raised_at) AS delta FROM andon.line_stops "
    f"WHERE stop_id <= {BASELINE_MAX_ID} AND status = 'OPEN') d "
    f"WHERE stop_id <= {BASELINE_MAX_ID} AND d.delta > interval '0'"
)


def refresh_times(conn, log: Callable = print) -> int:
    """DEMO ONLY. Shift every baseline stop forward in time so the newest open stop is 1 minute old.

    Keeps the gaps between stops (so the fingerprint, which uses relative times, is unchanged).
    Run after restore_stops. Runs as app_schema_owner and touches only andon.line_stops ids <= 200.
    """
    with conn.cursor() as cur:
        cur.execute(f"SET ROLE {OWNER_ROLE}")
        cur.execute(REFRESH_SQL)
        n = cur.rowcount
        cur.execute("RESET ROLE")
    conn.commit()
    log(f"stops: shifted {n} baseline rows to now")
    return n


def restore_stops(conn, log: Callable = print, baseline_open: Dict[int, Tuple[str, str]] = None) -> dict:
    """Delete stops above the baseline, put the six open stops back, re-point the id sequence.

    baseline_open: the open stops of this installation (setup records them); defaults to the original demo's.

    Runs as app_schema_owner (the signed-in person must be allowed to SET ROLE to it).
    Touches only andon.line_stops. Returns what changed.
    """
    changed = {"deleted": 0, "reopened": 0, "restored_rows": 0}
    with conn.cursor() as cur:
        cur.execute(f"SET ROLE {OWNER_ROLE}")
        cur.execute("DELETE FROM andon.line_stops WHERE stop_id > %s", (BASELINE_MAX_ID,))
        changed["deleted"] = cur.rowcount
        baseline_open = baseline_open or BASELINE_OPEN
        ids = sorted(baseline_open)
        cur.execute(
            "UPDATE andon.line_stops SET status = 'OPEN', closed_at = NULL "
            "WHERE stop_id = ANY(%s) AND (status <> 'OPEN' OR closed_at IS NOT NULL)",
            (ids,),
        )
        changed["reopened"] = cur.rowcount
        for stop_id, (station, reason) in baseline_open.items():
            cur.execute(
                "UPDATE andon.line_stops SET station_id = %s, reason_code = %s "
                "WHERE stop_id = %s AND (station_id <> %s OR reason_code <> %s)",
                (station, reason, stop_id, station, reason),
            )
            changed["restored_rows"] += cur.rowcount
        cur.execute(
            "SELECT setval(pg_get_serial_sequence('andon.line_stops', 'stop_id'), "
            "GREATEST((SELECT max(stop_id) FROM andon.line_stops), 1))"
        )
        cur.execute("RESET ROLE")
    conn.commit()
    log(f"stops: deleted {changed['deleted']}, reopened {changed['reopened']}, restored {changed['restored_rows']}")
    return changed


# ---- migration 002 ----------------------------------------------------------

def ledger_state(conn) -> dict:
    """Read-only: which versions are in the ledger and whether the acknowledgement columns exist."""
    with conn.cursor() as cur:
        cur.execute("SELECT version FROM andon.schema_migrations ORDER BY version")
        versions = [r[0] for r in cur.fetchall()]
        cur.execute(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'andon' "
            "AND table_name = 'line_stops' AND column_name LIKE 'acknowledged%'"
        )
        ack_columns = int(cur.fetchone()[0])
    conn.rollback()
    return {"versions": versions, "ack_columns": ack_columns}


def ledger_problems(state: dict) -> List[str]:
    problems = []
    extra = [v for v in state["versions"] if v != "001_init"]
    if extra:
        problems.append(f"ledger has {extra}")
    if "001_init" not in state["versions"]:
        problems.append("ledger lacks 001_init")
    if state["ack_columns"]:
        problems.append(f"{state['ack_columns']} acknowledgement columns exist")
    return problems


# ---- git: remove the merged hero change from main with a revert commit ------

Runner = Callable[[List[str]], str]


def hero_commit_to_revert(run: Runner, path: str = HERO_MIGRATION) -> Optional[Tuple[str, bool]]:
    """Return (commit, is_merge) for the commit on main's first-parent line that added `path`, or None.

    None means 002 is not on main (nothing to revert). Looks only at the current tree: if the file is
    gone, a previous revert already removed it.
    """
    try:
        run(["git", "cat-file", "-e", f"HEAD:{path}"])
    except Exception:  # noqa: BLE001 - the runner raises on a non-zero exit
        return None
    sha = run(["git", "log", "--first-parent", "--diff-filter=A", "--format=%H", "-n", "1", "--", path]).strip()
    if not sha:
        raise ResetError(f"{path} is on main but no first-parent commit added it; revert it by hand")
    parents = run(["git", "rev-list", "--parents", "-n", "1", sha]).split()[1:]
    return sha, len(parents) > 1


def revert_command(sha: str, is_merge: bool) -> List[str]:
    cmd = ["git", "revert", "--no-edit"]
    if is_merge:
        cmd += ["-m", "1"]
    return cmd + [sha]


def assert_safe_to_push_main(run: Runner) -> None:
    """Refuse unless local main is on main, clean, and has no commits origin/main lacks (we never push other work)."""
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).strip()
    if branch != "main":
        raise ResetError(f"The repo is on {branch!r}; check out main first")
    if run(["git", "status", "--porcelain", "--untracked-files=no"]).strip():
        raise ResetError("The working tree has uncommitted changes; commit or stash them first")
    ahead = run(["git", "rev-list", "origin/main..main"]).split()
    if ahead:
        raise ResetError(f"main has {len(ahead)} commits not on origin/main; push them first (the reset pushes only its revert)")


# ---- bundle variable overrides, feature-branch schema check, installed-skill drift ------------

# The bundle targets a UI deploy runs against (databricks.yml: dev and prod).
BUNDLE_TARGETS = ("dev", "prod")
OVERRIDE_FILE = "variable-overrides.json"
# Lakebase branch names the feature check compares against (dev and production are never feature branches).
FEATURE_CHECK_BRANCHES = ("dev", "production")

_ADD_CLAUSE_RE = re.compile(r"\bADD\b", re.IGNORECASE)
_ADD_CONSTRAINT_RE = re.compile(r"\s+CONSTRAINT\b", re.IGNORECASE)
_ADD_COLUMN_RE = re.compile(r"\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)\b", re.IGNORECASE)
_ADD_RESERVED_TOKENS = frozenset({"IF", "NOT", "EXISTS", "COLUMN", "CHECK", "UNIQUE", "PRIMARY", "FOREIGN", "EXCLUDE"})


def bundle_override_path(git_folder_root: str, target: str) -> str:
    """Where the Git folder keeps the bundle's variable overrides for one target (git-ignored)."""
    return f"{git_folder_root}/.databricks/bundle/{target}/{OVERRIDE_FILE}"


def bundle_overrides_bytes(catalog: str) -> bytes:
    """The override file the bundle reads: a flat {"catalog": "<value>"}, with no `variables` wrapper."""
    if not catalog or not catalog.strip():
        raise ResetError("catalog is empty: export BUNDLE_VAR_catalog=<catalog> first")
    return (json.dumps({"catalog": catalog}, indent=2) + "\n").encode()


def added_columns(sql: str) -> List[str]:
    """Column names a migration adds with ADD [COLUMN], in order and without repeats.

    Ignores SQL comments and ADD CONSTRAINT. Raises ResetError if any other ADD clause cannot be parsed.
    """
    text = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    text = re.sub(r"--[^\n]*", "", text)
    names: List[str] = []
    for m in _ADD_CLAUSE_RE.finditer(text):
        rest = text[m.end():]
        if _ADD_CONSTRAINT_RE.match(rest):
            continue
        cm = _ADD_COLUMN_RE.match(rest)
        if not cm or cm.group(1).upper() in _ADD_RESERVED_TOKENS:
            snippet = " ".join(rest[:40].split())
            raise ResetError(f"could not parse ADD clause: ADD {snippet}")
        name = cm.group(1).lower()
        if name not in names:
            names.append(name)
    return names


def feature_schema_problems(feature: str, expected: List[str], present: Dict[str, List[str]]) -> List[str]:
    """--check-feature: the feature branch has every column the new migration adds; dev and production have none."""
    if not expected:
        return ["the Git folder has no new migration that adds a column"]
    problems = []
    missing = [c for c in expected if c not in present.get(feature, [])]
    if missing:
        problems.append(f"{feature} is missing {', '.join(missing)}")
    for branch in FEATURE_CHECK_BRANCHES:
        extra = [c for c in expected if c in present.get(branch, [])]
        if extra:
            problems.append(f"{branch} already has {', '.join(extra)} (it must not)")
    return problems


def skill_drift_problems(skill: str, repo_bytes: bytes, installed: Optional[bytes], install_cmd: str) -> List[str]:
    """One installed skill copy must equal the repo copy byte for byte."""
    if installed is None:
        return [f"{skill}: not installed in your folder; run {install_cmd}"]
    if installed != repo_bytes:
        return [f"{skill}: installed copy differs from skills/{skill}/SKILL.md; run {install_cmd}"]
    return []
