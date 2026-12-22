"""The point-in-time recovery helpers. Unit tests only, no network."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import nbformat
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import pitr_lib as p  # noqa: E402
from andon_lakebase.migrate_lib import TargetError  # noqa: E402

T = datetime(2026, 12, 8, 22, 15, 30, tzinfo=timezone.utc)


def test_recover_branch_id_is_hhmm_in_utc():
    assert p.recover_branch_id(T) == "recover-2215"
    local = T.astimezone(timezone(timedelta(hours=-6)))
    assert p.recover_branch_id(local) == "recover-2215"


@pytest.mark.parametrize("bad", ["", "dev", "production", "recover-1", "recover-22155", "feat-ack", "recover-2215; drop"])
def test_only_recover_hhmm_names_are_accepted(bad):
    with pytest.raises(TargetError):
        p.assert_recover_branch(bad)


@pytest.mark.parametrize("branch", ["dev", "recover-0900"])
def test_bad_update_runs_on_the_branch_the_dev_app_serves(branch):
    assert p.assert_bad_update_target(branch) == branch


@pytest.mark.parametrize("branch,app", [("production", "andon-live-dev"), ("dev", "andon-live"), ("feat-ack", "andon-live-dev"), ("", "andon-live-dev")])
def test_bad_update_refuses_production_other_apps_and_unknown_branches(branch, app):
    with pytest.raises(TargetError):
        p.assert_bad_update_target(branch, app)


def test_restore_point_is_one_minute_ago_when_the_update_was_long_ago():
    assert p.restore_point(T, T - timedelta(minutes=10)) == T - timedelta(minutes=10, seconds=5)  # the earlier of the two


def test_restore_point_is_still_before_the_bad_update_when_run_quickly():
    bad = T - timedelta(seconds=20)
    assert p.restore_point(T, bad) == T - timedelta(minutes=1) < bad


def test_restore_point_without_a_marker_is_minutes_ago():
    assert p.restore_point(T, None, minutes_ago=2) == T - timedelta(minutes=2)


def test_restore_point_rejects_zero_minutes():
    with pytest.raises(ValueError):
        p.restore_point(T, None, minutes_ago=0)


class Cur:
    def __init__(self, c):
        self.c = c
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.c.sql.append((" ".join(sql.split()), params))
        self.rowcount = self.c.rowcount

    def fetchall(self):
        return self.c.rows


class Conn:
    def __init__(self, rows=None, rowcount=3):
        self.sql, self.rows, self.rowcount, self.commits = [], rows or [], rowcount, 0

    def cursor(self):
        return Cur(self)

    def commit(self):
        self.commits += 1


def test_bad_update_only_touches_open_stops_and_binds_the_station():
    c = Conn(rowcount=5)
    assert p.bad_update(c, "GA-04", log=lambda *_: None) == 5
    sql, params = c.sql[0]
    assert "status = 'OPEN'" in sql and params == ("GA-04", "GA-04") and "GA-04" not in sql
    assert c.commits == 1


def test_restore_stations_copies_only_open_stops_back():
    src = Conn(rows=[(1, "ST-A"), (2, "ST-B")])
    dst = Conn(rowcount=1)
    assert p.restore_stations(dst, src, log=lambda *_: None) == 2
    assert [params for _, params in dst.sql] == [("ST-A", 1, "ST-A"), ("ST-B", 2, "ST-B")]
    assert "status = 'OPEN'" in src.sql[0][0]


class FakeApps:
    def __init__(self, resources):
        self.app = type("A", (), {"resources": resources})()
        self.updated = None

    def get(self, name):
        return self.app

    def update(self, name, app):
        self.updated = (name, app)


def _w(resources):
    return type("W", (), {"apps": FakeApps(resources)})()


def test_repoint_refuses_production_and_the_prod_app():
    with pytest.raises(TargetError):
        p.repoint_app(_w([]), "production")
    with pytest.raises(TargetError):
        p.repoint_app(_w([]), "dev", app_name="andon-live")


def test_repoint_keeps_other_resources_and_sets_branch_and_database():
    other = type("R", (), {"name": "x", "postgres": None})()
    w = _w([other])
    p.repoint_app(w, "recover-2215")
    name, app = w.apps.updated
    assert name == "andon-live-dev"
    assert app.name == "andon-live-dev" and app.compute_size is None  # only resources are sent
    pg = [r for r in app.resources if r.postgres][0].postgres
    assert pg.branch == "projects/andon-live/branches/recover-2215"
    assert pg.database == "projects/andon-live/branches/recover-2215/databases/andon"
    assert other in app.resources


def test_bound_branch_reads_the_postgres_resource():
    r = type("R", (), {"postgres": type("P", (), {"branch": "projects/andon-live/branches/dev"})()})()
    assert p.bound_branch(_w([r])) == "dev"
    with pytest.raises(TargetError):
        p.bound_branch(_w([]))


def test_regrant_refuses_production():
    with pytest.raises(TargetError):
        p.regrant_dev_app(object(), "production")


def test_create_recover_branch_refuses_bad_names_and_production_as_source():
    with pytest.raises(TargetError):
        p.create_recover_branch(object(), "feat-ack", T)
    with pytest.raises(TargetError):
        p.create_recover_branch(object(), "recover-2215", T, source="production")


# ---- notebooks follow the repo rules -------------------------------------

@pytest.mark.parametrize("name", ["pitr_01_bad_update", "pitr_02_recover"])
def test_notebooks_have_markdown_before_every_code_cell_and_no_hr(name):
    nb = nbformat.read(ROOT / "notebooks" / f"{name}.ipynb", as_version=4)
    cells = nb.cells
    assert cells[0].cell_type == "markdown"
    for prev, cell in zip(cells, cells[1:]):
        if cell.cell_type == "code":
            assert prev.cell_type == "markdown", f"code cell without a markdown cell before it in {name}"
    for c in cells:
        if c.cell_type == "markdown":
            assert not any(line.strip() == "---" for line in c.source.splitlines())
        else:
            assert "spark.conf.set" not in c.source


def test_notebook_01_never_names_production_as_a_target():
    nb = json.loads((ROOT / "notebooks" / "pitr_01_bad_update.ipynb").read_text())
    code = "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
    assert "assert_bad_update_target" in code and "bound_branch" in code


def test_redeploy_refuses_other_apps_and_needs_a_source_path():
    with pytest.raises(TargetError):
        p.redeploy_app(_w([]), app_name="andon-live")
    w = _w([])
    w.apps.app.default_source_code_path = ""
    with pytest.raises(TargetError):
        p.redeploy_app(w)
