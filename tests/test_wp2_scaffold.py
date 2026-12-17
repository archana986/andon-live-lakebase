"""WP2 scaffold checks: layout, bundle skeleton, and no private info in the repo.

These tests read files only. No network, no workspace access.
"""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent

# Bracketed characters keep this file from matching its own patterns.
PRIVATE_PATTERN = re.compile(
    r"ad[b]-|740[5]|azuredatabrick[s]|@databricks[.]com|\bG[M]\b|vizien[t]",
    re.IGNORECASE,
)

SKIP_DIRS = {".git", ".databricks", "__pycache__", ".pytest_cache", ".venv"}

EXPECTED_DIRS = [
    "resources",
    "app/static",
    "migrations",
    "notebooks",
    "skills/andon-lakebase-dev",
    "scripts",
    "tests",
    "docs",
    "private",
]


@pytest.fixture(scope="module")
def bundle():
    return yaml.safe_load((ROOT / "databricks.yml").read_text())


@pytest.mark.parametrize("rel", EXPECTED_DIRS)
def test_layout_directory_exists(rel):
    if rel == "private" and not (ROOT / "private").is_dir():
        pytest.skip("private/ is excluded from the public export")
    assert (ROOT / rel).is_dir()


def test_bundle_name(bundle):
    assert bundle["bundle"]["name"] == "andon-live"


def test_required_variables_declared(bundle):
    assert {"catalog", "project_id", "postgres_branch", "postgres_database"} <= set(
        bundle["variables"]
    )


def test_targets_dev_default_and_prod(bundle):
    assert set(bundle["targets"]) == {"dev", "prod"}
    assert bundle["targets"]["dev"]["default"] is True
    assert not bundle["targets"]["prod"].get("default", False)


@pytest.mark.parametrize(
    "target,branch",
    [("dev", "dev"), ("prod", "production")],
)
def test_target_binds_to_expected_branch(bundle, target, branch):
    v = bundle["targets"][target]["variables"]
    assert v["postgres_branch"] == f"projects/andon-live/branches/{branch}"
    assert v["postgres_database"].startswith(f"projects/andon-live/branches/{branch}/")


def test_workspace_host_is_not_hardcoded(bundle):
    assert "host" not in bundle.get("workspace", {})
    for target in bundle["targets"].values():
        assert "host" not in target.get("workspace", {})


@pytest.mark.parametrize("entry", [".databricks/", ".env", "__pycache__/"])
def test_gitignore_covers(entry):
    lines = (ROOT / ".gitignore").read_text().splitlines()
    assert entry in lines


def test_gitignore_covers_raw_recordings_and_screenshots():
    lines = (ROOT / ".gitignore").read_text().splitlines()
    assert "private/evidence/raw/" in lines


# The scanner itself holds the patterns it looks for, so it is the one file this check skips.
SCANNER = Path("scripts/scan_private.sh")


def _repo_files():
    for p in ROOT.rglob("*"):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS) and p.relative_to(ROOT) != SCANNER:
            yield p


def test_no_private_info_in_repo():
    hits = []
    for p in _repo_files():
        try:
            text = p.read_text()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if PRIVATE_PATTERN.search(line):
                hits.append(f"{p.relative_to(ROOT)}:{i}")
    assert hits == []


def test_no_em_dashes_in_text_files():
    hits = [
        str(p.relative_to(ROOT))
        for p in _repo_files()
        if p.suffix in {".md", ".yml", ".yaml", ".py", ".txt"}
        and "\u2014" in p.read_text()
    ]
    assert hits == []


def test_private_pattern_detects_known_bad_strings():
    # Failure-path guard: the scanner itself must actually fire.
    assert PRIVATE_PATTERN.search("host adb" + "-123.example")
    assert PRIVATE_PATTERN.search("someone" + "@databricks" + ".com")
    assert not PRIVATE_PATTERN.search("Plant 1, Body Shop, Weld Cell 3")


# ---- private planning files must never land in the repo ---------------------

FORBIDDEN_NAMES = re.compile(r"^(ISAAC_.*\.md|CLICK_THROUGH\.html)$")


def test_no_private_planning_files_in_the_repo_folder():
    """ISAAC_*.md and CLICK_THROUGH.html live one folder up. They hold workspace links and review notes."""
    found = [
        str(p.relative_to(ROOT))
        for p in ROOT.rglob("*")
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS) and FORBIDDEN_NAMES.match(p.name)
    ]
    assert not found, f"private files in the repo folder, move them to the folder above: {found}"


@pytest.mark.parametrize("name", ["ISAAC_QUESTIONS.md", "ISAAC_RESEARCH_ANSWERS.md", "CLICK_THROUGH.html", "notes/ISAAC_X.md"])
def test_forbidden_name_pattern_matches_the_private_files(name):
    assert FORBIDDEN_NAMES.match(Path(name).name)


@pytest.mark.parametrize("name", ["README.md", "RUN_SHEET.md", "click_through.html", "ISAAC.txt"])
def test_forbidden_name_pattern_leaves_normal_files_alone(name):
    assert not FORBIDDEN_NAMES.match(name)
