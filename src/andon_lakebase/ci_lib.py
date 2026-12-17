"""Pure helpers for the pull-request dry run (F3): branch names, the delete guard, the PR comment, the column diff.

No network imports, so the tests run with fakes. The runner is scripts/ci/pr_dry_run.py and the
workflow is .github/workflows/pr-dry-run.yml.
"""
from __future__ import annotations

import os
import re
from typing import Iterable, List, Optional, Sequence, Set, Tuple

DEFAULT_CI_PROJECT = "andon-live-ci"
FORBIDDEN_CI_PROJECTS = frozenset({"andon-live"})
_PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")

CI_PREFIX = "ci-pr-"
CI_TTL_SECONDS = 4 * 3600  # the branch expires on its own if the close step never runs
COMMENT_MARKER = "<!-- andon-live-pr-dry-run -->"
PROTECTED = frozenset({"dev", "production", "main"})
_CI_RE = re.compile(r"^ci-pr-[1-9][0-9]{0,7}$")


def resolve_ci_project(project_id: Optional[str] = None) -> str:
    """Resolve ANDON_CI_PROJECT (default andon-live-ci) and refuse the live demo project (andon-live).

    Lakebase branch management requires CAN_MANAGE on the whole project, so CI runs in its own
    isolated project with zero permissions on andon-live.
    """
    raw = (project_id if project_id is not None else os.environ.get("ANDON_CI_PROJECT", DEFAULT_CI_PROJECT)).strip()
    if raw in FORBIDDEN_CI_PROJECTS:
        raise ValueError(f"Refusing to run CI against project {raw!r}: CI must use its own project (default {DEFAULT_CI_PROJECT!r})")
    if not _PROJECT_RE.match(raw):
        raise ValueError(f"Invalid CI project id {raw!r}: expected lowercase letters, digits and hyphens")
    return raw


def ci_branch_name(pr_number: int) -> str:
    """ci-pr-<number>. Refuses anything that is not a positive PR number."""
    if isinstance(pr_number, bool) or not isinstance(pr_number, int) or pr_number < 1:
        raise ValueError(f"PR number must be a positive integer, not {pr_number!r}")
    return f"{CI_PREFIX}{pr_number}"


def assert_ci_branch(name: str) -> str:
    """The only branches the dry run may create or delete. Never dev, production or main."""
    if name in PROTECTED or not _CI_RE.match(name or ""):
        raise ValueError(f"Refusing to touch branch {name!r}: the dry run only handles ci-pr-<number>")
    return name


def columns_added(dev_columns: Iterable[Tuple[str, str]], branch_columns: Iterable[Tuple[str, str]]) -> List[str]:
    """`table.column` for every column on the PR branch that dev does not have, sorted."""
    return sorted(f"{t}.{c}" for t, c in set(branch_columns) - set(dev_columns))


def comment_body(
    *,
    branch: str,
    migrations_applied: Sequence[str],
    columns_added_list: Sequence[str],
    test_passed: bool,
    test_summary: str,
    project: str = DEFAULT_CI_PROJECT,
    base_branch: str = "production",
) -> str:
    """The one PR comment. The marker lets the runner find and update it instead of adding a new one each push."""
    if not branch.startswith(CI_PREFIX):
        raise ValueError("comment_body is only for a ci-pr branch")
    migrations = ", ".join(migrations_applied) if migrations_applied else "none (already at the latest version)"
    columns = "\n".join(f"- `{c}`" for c in columns_added_list) if columns_added_list else "- none"
    verdict = "passed" if test_passed else "FAILED"
    return "\n".join([
        COMMENT_MARKER,
        "### Lakebase dry run",
        "",
        f"Lakebase branch: `{branch}` in project `{project}` (created from `{base_branch}`, expires after 4 hours, deleted when the PR closes).",
        "",
        f"- **Migrations applied:** {migrations}",
        f"- **Columns added compared with `{base_branch}`:**",
        columns,
        f"- **Integration tests on the branch:** {verdict}",
        "",
        "```",
        test_summary.strip()[-1500:] or "(no output)",
        "```",
        "",
        "Nothing here touches `andon-live` (`dev` or `production`).",
    ])


def diff_summary(dev: Set[Tuple[str, str]], branch: Set[Tuple[str, str]]) -> dict:
    """Small summary for logs: how many columns the branch adds and removes compared with dev."""
    return {"added": sorted(branch - dev), "removed": sorted(dev - branch)}
