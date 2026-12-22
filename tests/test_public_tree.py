"""Guard tests for the public repository tree and private-value scanner.

Keeps internal artifacts, handoff-named tests, plan-ID tags, oversized files,
and personal scan patterns out of the tracked public tree.
"""
import fnmatch
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SELF_REL = "tests/test_public_tree.py"
MAX_FILE_BYTES = 1_048_576  # 1 MB (docs/images/architecture.png is ~337 KB)
# The slide deck is the one exception, by exact path only: a 52-page PDF of screenshots.
DECK_REL = "docs/deck.pdf"
DECK_MAX_BYTES = 10 * 1_048_576  # 10 MB

FORBIDDEN_NAME_PATTERNS = [
    "private/*",
    "*.mp4",
    "*.mov",
    "capture_*/*",
    "dryrun_*/*",
    "*HANDOFF*.md",
    "*_RUN_SHEET*.md",
    "STEP_LOG.md",
    "*.log",
    "TRANSCRIPT_*.md",
    "RESUME_*.md",
]

HANDOFF_TEST_RE = re.compile(r"(^|/)test_(h|wp)[0-9]")
PLAN_ID_TAG_RE = re.compile(r"\((F|B|H|WP|G)[0-9][a-z]?\)|\bBeat [0-9]")
STALE_MIGRATION_NAME = "002_demo_note"


def _tracked_files():
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout
    return [line for line in out.splitlines() if line]


def _find_local_patterns_file():
    candidates = [
        ROOT / "private" / "scan_patterns.local",
        ROOT.parent / "_archive" / "andon-live-lakebase-emu" / "private" / "scan_patterns.local",
        ROOT.parent / "andon-live-lakebase" / "private" / "scan_patterns.local",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def test_no_internal_artifacts_are_tracked():
    hits = []
    for rel in _tracked_files():
        name = Path(rel).name
        for pat in FORBIDDEN_NAME_PATTERNS:
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(name, pat):
                hits.append(f"{rel} matches {pat}")
    assert hits == []


def test_no_handoff_named_test_files():
    hits = [rel for rel in _tracked_files() if HANDOFF_TEST_RE.search(rel)]
    assert hits == []


def test_no_plan_id_tags_in_tracked_text_files():
    hits = []
    for rel in _tracked_files():
        if rel == SELF_REL:
            continue
        p = ROOT / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if PLAN_ID_TAG_RE.search(line):
                hits.append(f"{rel}:{i}: {line.strip()}")
    assert hits == []


def test_no_tracked_text_file_mentions_demo_note_migration():
    hits = []
    for rel in _tracked_files():
        if rel == SELF_REL:
            continue
        p = ROOT / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if STALE_MIGRATION_NAME in line:
                hits.append(f"{rel}:{i}: {line.strip()}")
    assert hits == []


def test_no_tracked_file_exceeds_one_megabyte():
    hits = []
    for rel in _tracked_files():
        if rel == DECK_REL:
            continue  # checked against its own limit below
        p = ROOT / rel
        if p.is_file() and p.stat().st_size > MAX_FILE_BYTES:
            hits.append(f"{rel} ({p.stat().st_size} bytes)")
    assert hits == []


def test_deck_pdf_is_tracked_and_under_ten_megabytes():
    deck = ROOT / DECK_REL
    assert deck.is_file(), f"{DECK_REL} is missing"
    assert DECK_REL in _tracked_files(), f"{DECK_REL} is not tracked"
    assert deck.stat().st_size <= DECK_MAX_BYTES, f"{DECK_REL} is {deck.stat().st_size} bytes"



def test_scan_private_fails_on_a_temp_file_matching_local_patterns(tmp_path):
    patterns_file = tmp_path / "scan_patterns.local"
    patterns_file.write_text("# comment\nsecret-local-sentinel-token\n")
    sample = tmp_path / "sample.txt"
    sample.write_text("harmless line\ncontains SECRET-LOCAL-SENTINEL-TOKEN here\n")
    env = dict(os.environ, SCAN_PATTERNS_FILE=str(patterns_file))
    res = subprocess.run(
        ["bash", str(ROOT / "scripts" / "scan_private.sh"), str(sample)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode == 1
    assert "local pattern" in res.stdout


def test_scan_private_script_contains_no_local_patterns():
    local_file = _find_local_patterns_file()
    if local_file is None:
        pytest.skip("no local scan_patterns.local file present")
    script_text = (ROOT / "scripts" / "scan_private.sh").read_text()
    for raw in local_file.read_text().splitlines():
        pat = raw.strip()
        if not pat or pat.startswith("#"):
            continue
        assert not re.search(pat, script_text, re.I), "public scanner contains a local pattern"
