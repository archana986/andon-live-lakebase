"""Static checks on resources/lakebase.yml (no network, no workspace access)."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def root_cfg():
    return yaml.safe_load((ROOT / "databricks.yml").read_text())


@pytest.fixture(scope="module")
def res():
    cfg = yaml.safe_load((ROOT / "resources" / "lakebase.yml").read_text())
    # Lakebase infra is owned by exactly one target, so it is deployed once.
    assert set(cfg["targets"]) == {"prod"}
    return cfg["targets"]["prod"]["resources"]


def test_direct_engine_is_explicit(root_cfg):
    assert root_cfg["bundle"]["engine"] == "direct"


def test_project(res):
    p = res["postgres_projects"]["lakebase_project"]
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


def test_dev_branch_children_of_production_without_expiry(res):
    b = res["postgres_branches"]["dev"]
    assert b["branch_id"] == "dev"
    assert b["no_expiry"] is True
    assert b["source_branch"] == "${resources.postgres_branches.production.name}"
    assert not b.get("is_protected", False)


def test_no_feature_or_recovery_branches_in_bundle(res):
    assert set(res["postgres_branches"]) == {"production", "dev"}


@pytest.mark.parametrize("key", ["primary_production", "primary_dev"])
def test_endpoint_is_small_read_write_primary(res, key):
    e = res["postgres_endpoints"][key]
    assert e["endpoint_id"] == "primary"
    assert e["endpoint_type"] == "ENDPOINT_TYPE_READ_WRITE"
    assert 0.5 <= e["autoscaling_limit_min_cu"] <= 1
    assert e["autoscaling_limit_max_cu"] == 2
    assert e["replace_existing"] is True


def test_dev_scales_to_zero_and_prod_suspends_slowly(res):
    dev = res["postgres_endpoints"]["primary_dev"]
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
