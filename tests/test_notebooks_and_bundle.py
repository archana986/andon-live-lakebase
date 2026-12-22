"""Structure checks for the notebooks, job definitions and migration folder."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NOTEBOOKS = ["migrate", "seed"]


def _nb(name):
    return json.loads((ROOT / "notebooks" / f"{name}.ipynb").read_text())


@pytest.mark.parametrize("name", NOTEBOOKS)
def test_first_cell_is_markdown_title(name):
    cells = _nb(name)["cells"]
    assert cells[0]["cell_type"] == "markdown"
    assert "".join(cells[0]["source"]).startswith("# ")


@pytest.mark.parametrize("name", NOTEBOOKS)
def test_every_code_cell_follows_a_markdown_cell(name):
    cells = _nb(name)["cells"]
    for i, c in enumerate(cells):
        if c["cell_type"] == "code":
            assert i > 0 and cells[i - 1]["cell_type"] == "markdown"


@pytest.mark.parametrize("name", NOTEBOOKS)
def test_no_horizontal_rules_in_markdown(name):
    for c in _nb(name)["cells"]:
        if c["cell_type"] == "markdown":
            assert "---" not in "".join(c["source"])


@pytest.mark.parametrize("name", NOTEBOOKS)
def test_no_spark_conf_set_and_pip_install_present(name):
    src = "\n".join("".join(c["source"]) for c in _nb(name)["cells"] if c["cell_type"] == "code")
    assert "spark.conf.set" not in src
    assert "%pip install" in src and "psycopg" in src


@pytest.mark.parametrize("name", NOTEBOOKS)
def test_notebooks_check_the_target_before_connecting(name):
    src = "\n".join("".join(c["source"]) for c in _nb(name)["cells"] if c["cell_type"] == "code")
    assert src.index("validate_target") < src.index("primary_endpoint")


def test_seed_never_reads_personal_columns():
    src = "\n".join("".join(c["source"]) for c in _nb("seed")["cells"] if c["cell_type"] == "code")
    assert "logged_by" not in src and "note" not in src.split("line_events")[1].split("\n")[0]


def test_jobs_yaml_refers_to_existing_notebooks():
    text = (ROOT / "resources" / "jobs.yml").read_text()
    for rel in re.findall(r"notebook_path:\s*\.\./(\S+)", text):
        assert (ROOT / rel).is_file(), rel


def test_jobs_default_to_no_production_confirmation():
    text = (ROOT / "resources" / "jobs.yml").read_text()
    assert re.search(r"name: confirm_prod\s*\n\s*default: \"\"", text)


def test_prod_migrate_job_runs_as_the_deployer_and_the_target_has_no_run_as():
    """Bundles reject a target-level run_as when the bundle contains an app."""
    bundle = (ROOT / "databricks.yml").read_text()
    assert "run_as:" not in re.sub(r"(?m)^\s*#.*$", "", bundle)
    jobs = (ROOT / "resources" / "jobs.yml").read_text()
    prod = jobs.split("  prod:")[1]
    dev = jobs.split("  prod:")[0].split("targets:")[1]
    assert re.search(r"run_as:\s*\n\s*service_principal_name: \$\{var\.deployer_sp\}", prod)
    assert "run_as" not in dev


def test_synced_tables_are_snapshot_on_production():
    text = (ROOT / "resources" / "data.yml").read_text()
    assert text.count("scheduling_policy: SNAPSHOT") == 2
    # A reference (not a string) so the deploy creates the production branch first.
    assert text.count("branch: ${resources.postgres_branches.production.name}") == 2
    assert "dev" not in re.findall(r"branch: (\S+)", text)[0]


def test_source_schema_is_only_read():
    # The bundle never creates or alters the andon_demo source schema.
    text = (ROOT / "resources" / "data.yml").read_text()
    assert not re.search(r"^\s+name: andon_demo", text, re.M)


def test_migrations_are_forward_only():
    names = sorted(p.name for p in (ROOT / "migrations").iterdir())
    assert names and names[0] == "001_init.sql"
    assert all(n.endswith(".sql") and n.split("_", 1)[0].isdigit() for n in names)
    assert not any("undo" in n or "down" in n for n in names)


# ---- Migration and bundle review checks ---------------------------------

import yaml  # noqa: E402

ANSWER_KEY = ROOT.parent / "spike_artifacts" / "s6-app-genie-code-output" / "migrations" / "002_ack.sql"


def _bundle():
    return yaml.safe_load((ROOT / "databricks.yml").read_text())


def test_dev_target_does_not_use_development_mode():
    dev = _bundle()["targets"]["dev"]
    assert "mode" not in dev
    assert dev["workspace"]["root_path"].endswith("/.bundle/${bundle.name}/${bundle.target}")
    assert dev["variables"]["job_suffix"] == "-dev"


def test_prod_keeps_production_mode_and_no_job_suffix():
    prod = _bundle()["targets"]["prod"]
    assert prod["mode"] == "production"
    assert "job_suffix" not in prod.get("variables", {})


def test_job_names_have_no_username_prefix():
    text = (ROOT / "resources" / "jobs.yml").read_text()
    assert "name: andon-live-migrate${var.job_suffix}" in text
    assert "name: andon-live-seed-dev" in text
    assert "[dev" not in text


def test_no_required_runner_parameter_anywhere():
    """The deployer id must not come from a parameter, which a run can override."""
    for rel in ("databricks.yml", "resources/jobs.yml", "notebooks/migrate.ipynb", "src/andon_lakebase/migrate_lib.py"):
        assert "required_runner" not in (ROOT / rel).read_text(), rel


def test_migrate_notebook_resolves_the_deployer_by_name_before_connecting():
    src = "\n".join("".join(c["source"]) for c in _nb("migrate")["cells"] if c["cell_type"] == "code")
    assert "deployer_application_id(w)" in src
    assert "dbutils.widgets.get(\"deployer" not in src
    assert src.index("assert_runner_allowed") < src.index("primary_endpoint")
    assert src.index("deployer_application_id") < src.index("assert_runner_allowed")


def test_explicit_permissions_are_kept_and_the_warning_is_documented():
    for rel in ("databricks.yml", "resources/lakebase.yml", "resources/jobs.yml", "docs/SETUP.md"):
        assert "already has permissions set" in (ROOT / rel).read_text(), rel
    assert "CAN_MANAGE_RUN" in (ROOT / "resources" / "jobs.yml").read_text()
    assert "CAN_USE" in (ROOT / "resources" / "lakebase.yml").read_text()


def test_skill_has_the_not_valid_hard_rule():
    skill = (ROOT / "skills" / "andon-lakebase-dev" / "SKILL.md").read_text()
    assert "adding a check constraint to an existing table with data" in skill.lower()
    assert "NOT VALID" in skill
    assert "backfill" in skill.lower()


@pytest.mark.skipif(not ANSWER_KEY.is_file(), reason="spike answer key not present")
def test_answer_key_close_check_is_not_valid_and_pair_check_is_plain():
    sql = ANSWER_KEY.read_text()
    close = sql.split("line_stops_close_requires_ack_chk\n      CHECK")[1].split(";")[0]
    pair = sql.split("line_stops_ack_pair_chk\n      CHECK")[1].split(";")[0]
    assert "NOT VALID" in close
    assert "NOT VALID" not in pair
