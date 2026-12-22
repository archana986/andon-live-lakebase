"""Checks for the step-by-step tutorial in tutorial/.

Every notebook is valid nbformat v4 and markdown-only. Every image link resolves, and every image is
under 1 MB. Each step id from 1.1 to 5.6 (3.7 is dropped) appears in exactly one chapter.
"""
import importlib.util
import re
from collections import Counter
from pathlib import Path

import nbformat
import pytest

ROOT = Path(__file__).resolve().parents[1]
TUT = ROOT / "tutorial"
NB = TUT / "databricks"
MAX_IMAGE_BYTES = 1_048_576


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_tutorial_md", ROOT / "scripts" / "build_tutorial_md.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

CHAPTERS = [
    "00_overview",
    "01_setup",
    "02_branch_code_and_data",
    "03_agent_builds_the_feature",
    "04_review_and_promote",
    "05_recover_point_in_time",
    "06_reset_and_cleanup",
]

# The step ids from the outline (PHASE0 "Tutorial chapters"), 3.7 dropped.
EXPECTED_STEP_IDS = (
    [f"1.{n}" for n in range(1, 5)]
    + [f"2.{n}" for n in range(1, 9)]
    + [f"3.{n}" for n in range(1, 7)]
    + [f"4.{n}" for n in range(1, 16)]
    + [f"5.{n}" for n in range(1, 7)]
)

# "### 2.1 Title" is a step. "### 3.1a" is a sub-step and does not count (the lookahead rejects a letter).
STEP_HEADING_RE = re.compile(r"^#{2,4} (\d\.\d+)(?![0-9a-z])", re.MULTILINE)
IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")


def _read(name):
    return nbformat.read(NB / f"{name}.ipynb", as_version=4)


def _markdown_text(nb):
    return "\n".join("".join(c.source) for c in nb.cells if c.cell_type == "markdown")


@pytest.mark.parametrize("name", CHAPTERS)
def test_notebook_is_valid_nbformat_v4(name):
    nb = _read(name)
    nbformat.validate(nb)
    assert nb.nbformat == 4


@pytest.mark.parametrize("name", CHAPTERS)
def test_notebook_starts_with_a_markdown_title(name):
    nb = _read(name)
    assert nb.cells[0].cell_type == "markdown"
    assert nb.cells[0].source.startswith("# ")


@pytest.mark.parametrize("name", CHAPTERS)
def test_notebook_has_no_outputs_or_execution_counts(name):
    nb = _read(name)
    for cell in nb.cells:
        if cell.cell_type == "code":
            assert cell.outputs == [], name
            assert cell.execution_count is None, name


@pytest.mark.parametrize("name", CHAPTERS)
def test_every_code_cell_follows_a_markdown_cell(name):
    nb = _read(name)
    for i, cell in enumerate(nb.cells):
        if cell.cell_type == "code":
            assert i > 0 and nb.cells[i - 1].cell_type == "markdown", f"{name} cell {i}"


@pytest.mark.parametrize("name", CHAPTERS)
def test_markdown_has_no_horizontal_rules(name):
    # Databricks builds the table of contents from headings; a line of three hyphens breaks it.
    nb = _read(name)
    for line in _markdown_text(nb).splitlines():
        assert line.strip() != "---", name


@pytest.mark.parametrize("name", CHAPTERS)
def test_every_image_link_resolves_to_a_file(name):
    nb = _read(name)
    missing = []
    for target in IMAGE_RE.findall(_markdown_text(nb)):
        if target.startswith(("http://", "https://")):
            continue
        if not (NB / target).resolve().is_file():
            missing.append(target)
    assert missing == [], name


def test_every_tutorial_image_is_under_one_megabyte():
    images = sorted((TUT / "images").rglob("*.png"))
    assert images, "no tutorial screenshots found"
    too_big = [f"{p.relative_to(ROOT)} ({p.stat().st_size} bytes)" for p in images if p.stat().st_size > MAX_IMAGE_BYTES]
    assert too_big == []


def test_step_ids_1_1_to_5_6_each_appear_in_exactly_one_chapter():
    found = Counter()
    for name in CHAPTERS:
        for sid in STEP_HEADING_RE.findall(_markdown_text(_read(name))):
            found[sid] += 1
    assert sorted(found) == sorted(EXPECTED_STEP_IDS), (
        f"missing: {sorted(set(EXPECTED_STEP_IDS) - set(found))}, "
        f"unexpected: {sorted(set(found) - set(EXPECTED_STEP_IDS))}"
    )
    assert {sid: n for sid, n in found.items() if n != 1} == {}


def test_step_3_7_is_dropped():
    for name in CHAPTERS:
        assert "3.7" not in STEP_HEADING_RE.findall(_markdown_text(_read(name)))


def test_the_chapters_are_the_seven_listed_in_the_readme():
    readme = (ROOT / "README.md").read_text()
    for name in CHAPTERS:
        assert f"tutorial/{name}.md" in readme, name
    assert "To run it in Databricks, import the notebook of the same name from `tutorial/databricks/`." in readme


def test_overview_lists_markdown_chapters_and_databricks_import_note():
    overview = _markdown_text(_read("00_overview"))
    for name in CHAPTERS[1:]:
        assert f"({name}.md)" in overview, name
    assert "To run it in Databricks, import the notebook of the same name from `tutorial/databricks/`." in overview


@pytest.mark.parametrize("name", CHAPTERS)
def test_markdown_mirror_matches_notebook_generator(name):
    builder = _load_builder()
    nb_path = NB / f"{name}.ipynb"
    md_path = TUT / f"{name}.md"
    assert md_path.is_file(), f"missing {md_path.relative_to(ROOT)}"
    assert md_path.read_text(encoding="utf-8") == builder.notebook_to_markdown(nb_path), (
        f"{md_path.relative_to(ROOT)} is out of sync; run python scripts/build_tutorial_md.py"
    )


@pytest.mark.parametrize("name", CHAPTERS)
def test_markdown_mirror_image_links_resolve_and_are_relative(name):
    md_text = (TUT / f"{name}.md").read_text(encoding="utf-8")
    missing = []
    absolute = []
    for target in IMAGE_RE.findall(md_text):
        if target.startswith(("http://", "https://")) or "raw.githubusercontent.com" in target:
            absolute.append(target)
            continue
        if not (TUT / target).resolve().is_file():
            missing.append(target)
    assert absolute == [], f"{name}.md uses absolute image URLs: {absolute}"
    assert missing == [], f"{name}.md has broken image links: {missing}"
