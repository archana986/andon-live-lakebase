"""Static checks on resources/lakebase.yml (no network, no workspace access)."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def root_cfg():
    return yaml.safe_load((ROOT / "databricks.yml").read_text())


@pytest.fixture(scope="module")
def cfg():
    return yaml.safe_load((ROOT / "resources" / "lakebase.yml").read_text())


@pytest.fixture(scope="module")
def res(cfg):
    # Setup builds dev first: dev owns the project, dev and its compute. prod (the promotion)
    # adopts production and owns its compute, the deployer role and the snapshot schedule.
    assert set(cfg["targets"]) == {"prod", "dev"}
    return cfg["targets"]["prod"]["resources"]


@pytest.fixture(scope="module")
def dev_res(cfg):
    return cfg["targets"]["dev"]["resources"]


def test_direct_engine_is_explicit(root_cfg):
    assert root_cfg["bundle"]["engine"] == "direct"


def test_project_is_created_by_the_dev_deploy(res, dev_res):
    assert "postgres_projects" not in res
    p = dev_res["postgres_projects"]["lakebase_project"]
    assert p["project_id"] == "${var.project_id}"
    assert p["pg_version"] == 17
    assert p["lifecycle"]["prevent_destroy"] is True
    assert "purge_on_delete" not in p or p["purge_on_delete"] is False


def test_production_branch_is_protected_and_adopted(res):
    b = res["postgres_branches"]["production"]
    assert b["branch_id"] == "production"
    assert b["is_protected"] is True
    assert b["replace_existing"] is True
    assert b["no_expiry"] is True


def test_dev_branch_is_made_by_the_dev_deploy(dev_res):
    # The first deploy: dev is a copy of the new, empty production. Setup builds the original app on dev.
    b = dev_res["postgres_branches"]["dev"]
    assert b["branch_id"] == "dev"
    assert b["no_expiry"] is True
    assert b["parent"] == "${resources.postgres_projects.lakebase_project.name}"
    assert b["source_branch"] == "${resources.postgres_projects.lakebase_project.name}/branches/production"
    assert not b.get("is_protected", False)
    assert set(dev_res) == {"postgres_projects", "postgres_branches", "postgres_endpoints"}


def test_production_is_adopted_by_the_prod_deploy(res):
    assert res["postgres_branches"]["production"]["parent"] == "projects/${var.project_id}"


def test_no_feature_or_recovery_branches_in_bundle(res, dev_res):
    assert set(res["postgres_branches"]) == {"production"}
    assert set(dev_res["postgres_branches"]) == {"dev"}


def test_dev_app_waits_for_the_dev_branch(root_cfg):
    pg = root_cfg["targets"]["dev"]["resources"]["apps"]["andon_live"]["resources"][0]["postgres"]
    assert pg["branch"] == "${resources.postgres_branches.dev.name}"
    assert pg["database"] == "${resources.postgres_branches.dev.name}/databases/andon"


def test_synced_tables_name_the_production_branch_as_a_string():
    # On purpose not a resource reference: on a first deploy the synced tables must fail until part 2
    # creates the database with id `andon`. With a reference they wait for the branch, then auto-create
    # a database with a random id, and the app (bound to databases/andon) can't find it.
    data = yaml.safe_load((ROOT / "resources" / "data.yml").read_text())
    for t in data["targets"]["prod"]["resources"]["postgres_synced_tables"].values():
        assert t["branch"] == "projects/andon-live/branches/production"


@pytest.mark.parametrize("key", ["primary_production", "primary_dev"])
def test_endpoint_is_small_read_write_primary(res, dev_res, key):
    e = {**res["postgres_endpoints"], **dev_res["postgres_endpoints"]}[key]
    assert e["endpoint_id"] == "primary"
    assert e["endpoint_type"] == "ENDPOINT_TYPE_READ_WRITE"
    assert 0.5 <= e["autoscaling_limit_min_cu"] <= 1
    assert e["autoscaling_limit_max_cu"] == 2
    assert e["replace_existing"] is True


def test_dev_scales_to_zero_and_prod_suspends_slowly(res, dev_res):
    dev = dev_res["postgres_endpoints"]["primary_dev"]
    prod = res["postgres_endpoints"]["primary_production"]
    assert not dev.get("no_suspension", False)
    secs = lambda e: int(str(e["suspend_timeout_duration"]).rstrip("s"))
    assert secs(prod) > secs(dev)


def test_roles_and_databases_are_not_in_the_bundle(res):
    # The API rejects NO_LOGIN roles, and a database needs a role resource,
    # so both are created outside the bundle (docs/SETUP.md).
    # The migrate job adds one role: the deployer service principal (an OAuth login role).
    roles = res.get("postgres_roles", {})
    assert set(roles) <= {"deployer"}
    for r in roles.values():
        assert r["identity_type"] == "SERVICE_PRINCIPAL"
        assert r["auth_method"] == "LAKEBASE_OAUTH_V1"
    assert "postgres_databases" not in res


def test_snapshot_schedule_on_production_only(res):
    schedules = res["postgres_snapshot_schedules"]
    assert len(schedules) == 1
    s = next(iter(schedules.values()))
    assert s["branch"] == "${resources.postgres_branches.production.name}"
    cadence = s["schedule"][0]
    assert "daily_schedule" in cadence
    assert cadence["retention"] == "604800s"  # 7 days


def test_nothing_outside_andon_live_is_referenced():
    text = (ROOT / "resources" / "lakebase.yml").read_text()
    for other in ["digital-andon", "andon-spike", "andon_demo"]:
        assert other not in text
