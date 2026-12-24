"""SDK version pins for the Lakebase (postgres) API. Fakes only: no network, no live workspace."""
import sys
from pathlib import Path

from databricks.sdk.service.postgres import RoleAttributes, RoleMembershipRole

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def test_sdk_postgres_types_and_version_pins():
    # Confirm real SDK >=0.170.0 types exist and pins are updated.
    assert RoleAttributes is not None
    assert RoleMembershipRole.DATABRICKS_SUPERUSER is not None

    req_dev = (ROOT / "requirements-dev.txt").read_text()
    assert "databricks-sdk>=0.170.0" in req_dev
    assert "databricks-sdk>=0.81.0" not in req_dev


def test_no_pr_dry_run_workflow_ships():
    # The pull-request dry run was removed (it needs a CI service principal and GitHub secrets that no
    # tutorial step creates). docs/SETUP.md section 8 explains how to add one yourself.
    assert not (ROOT / ".github" / "workflows" / "pr-dry-run.yml").exists()
    assert not (ROOT / "scripts" / "ci" / "pr_dry_run.py").exists()
    setup = (ROOT / "docs" / "SETUP.md").read_text()
    assert "## 8. Optional: add your own pull-request check" in setup
