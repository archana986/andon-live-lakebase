"""The workspace setup route: setup/00_settings ... 06_reset_or_remove, and chapter 01 that walks through it. No network."""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SETUP = ROOT / "setup"
sys.path.insert(0, str(ROOT / "src"))
ORDER = ["00_settings", "01_prepare", "02_build_dev", "03_finish_dev", "04_promote_prod", "05_finish_prod",
         "06_reset_or_remove"]


def _src(name: str) -> str:
    return (SETUP / f"{name}.py").read_text()


def test_setup_notebooks_exist_in_order_and_in_source_format():
    # Source format (.py): running a notebook never changes the file, so a Git folder pull never conflicts.
    assert sorted(p.stem for p in SETUP.glob("*.py")) == ORDER
    assert not list(SETUP.glob("*.ipynb"))
    for name in ORDER:
        assert _src(name).startswith("# Databricks notebook source\n# /// script\n"), name


def test_only_settings_and_the_checkpoints_have_widgets():
    with_widgets = {n for n in ORDER if "dbutils.widgets." in _src(n)}
    assert with_widgets == {"00_settings", "04_promote_prod", "06_reset_or_remove"}


def test_settings_default_to_the_workspace_catalog_and_are_saved_once():
    s = _src("00_settings")
    assert "current_catalog()" in s and "save_settings" in s
    for name in ORDER[1:]:
        assert "load_settings(ROOT)" in _src(name), name


@pytest.mark.parametrize("name,next_hint", [
    ("01_prepare", "Deployments > dev > Deploy"),
    ("02_build_dev", "Deployments > dev > Deploy again"),
    ("03_finish_dev", "Deployments > prod > Deploy"),
    ("04_promote_prod", "setup/05_finish_prod"),
])
def test_each_notebook_ends_with_the_next_step(name, next_hint):
    assert next_hint in _src(name)


def test_dev_is_built_and_checked_before_the_promotion():
    # Archana's rule: build the original app on dev, check it, then promote.
    assert "Check the dev app now" in _src("03_finish_dev")
    assert 'run_migrate(w, "dev")' in _src("03_finish_dev")
    assert 'run_migrate(w, "production")' in _src("05_finish_prod")
    assert 'ensure_database(w, "production")' in _src("02_build_dev")  # before the promotion deploy binds to it


def test_owner_sql_is_a_checkpoint():
    s = _src("04_promote_prod")
    assert 'dbutils.widgets.dropdown("confirm_owner_sql", "no"' in s
    assert s.index("owner_sql(ROOT") < s.index("run_owner_sql(")


def test_reset_or_remove_needs_a_confirm_and_check_is_read_only():
    s = _src("06_reset_or_remove")
    assert 'dbutils.widgets.dropdown("mode", "check"' in s
    assert 'MODE != "check" and dbutils.widgets.get("confirm").strip() != MODE' in s


def test_owner_sql_records_001_and_grants_as_the_owner():
    from andon_lakebase import setup_lib  # noqa: E402

    sql = setup_lib.owner_sql(ROOT, "00000000-0000-0000-0000-000000000000")
    ledger, reset, grant = (sql.index("INSERT INTO andon.schema_migrations"), sql.index("RESET ROLE;"),
                            sql.index("GRANT app_schema_owner TO \"00000000"))
    assert ledger < reset < grant


def test_save_settings_rejects_odd_names(tmp_path):
    from andon_lakebase import setup_lib

    with pytest.raises(setup_lib.SetupStop):
        setup_lib.save_settings(tmp_path, "my-catalog")
    written = setup_lib.save_settings(tmp_path, "main", "andon_demo")
    assert json.loads((tmp_path / ".databricks" / "andon_settings.json").read_text()) == {"catalog": "main", "source_schema": "andon_demo"}
    assert len(written) == 3


def _chapter01() -> str:
    return (ROOT / "tutorial" / "01_setup.md").read_text()


def test_chapter01_main_path_is_workspace_only():
    t = _chapter01()
    main_path = "\n".join(l for l in t.splitlines() if not l.startswith("Prefer the CLI?"))
    for laptop in ("git clone", "python3 -m venv", "pytest", "databricks auth login", "scripts/setup.sh"):
        assert laptop not in main_path, laptop


def test_chapter01_setup_steps_follow_dev_first_and_each_has_a_cli_line():
    t = _chapter01()
    order = [t.index(s) for s in ("### A1", "### A2", "### A3", "### A4", "### A5", "### A6", "### A7", "### A8", "### A9")]
    assert order == sorted(order)
    assert t.index("setup/03_finish_dev") < t.index("### A7 Promote")
    steps = re.split(r"\n### A\d ", t)[1:10]
    for i, body in enumerate(steps, start=1):
        if i in (5, 6, 9):  # notebook-only steps, covered by the A3 line (setup.sh runs A3 to A9)
            continue
        assert "Prefer the CLI?" in body, f"A{i}"


def test_setup_sh_matches_the_notebook_order():
    s = (ROOT / "scripts" / "setup.sh").read_text()
    order = [s.index(x) for x in ('step "4 bundle deploy -t dev', 'step "5 build dev', 'step "6 bundle deploy -t dev again',
                                  'step "7 finish dev', 'step "8 bundle deploy -t prod', 'step "9 owner role',
                                  'step "10 finish prod', 'step "11 check')]
    assert order == sorted(order)
