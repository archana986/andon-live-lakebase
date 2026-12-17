"""WP5: the Andon Live app. Unit tests use a fake database, no network."""
import re
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
sys.path.insert(0, str(APP_DIR))

import app as andon_app  # noqa: E402
import db  # noqa: E402

ENDPOINT = "projects/andon-live/branches/dev/endpoints/primary"


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((" ".join(sql.split()), params))
        self.sql = " ".join(sql.split())

    def fetchall(self):
        return self.conn.rows_for(self.sql)

    def fetchone(self):
        rows = self.conn.rows_for(self.sql)
        return rows[0] if rows else None


class FakeConn:
    def __init__(self, rows=None):
        self.executed, self.rows = [], rows or {}

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rolled_back = True

    def rows_for(self, sql):
        for key, rows in self.rows.items():
            if key in sql:
                return rows
        return []


@pytest.fixture
def make_client(monkeypatch):
    monkeypatch.setenv("LAKEBASE_ENDPOINT", ENDPOINT)

    def _make(rows=None):
        conn = FakeConn(rows)
        andon_app.app.dependency_overrides[andon_app.get_conn] = lambda: conn
        # no lifespan: the pool is never opened in unit tests
        return TestClient(andon_app.app), conn

    yield _make
    andon_app.app.dependency_overrides.clear()


def test_info_reports_the_branch_derived_from_the_endpoint(make_client):
    client, _ = make_client()
    body = client.get("/api/info").json()
    assert body == {"branch": "dev", "branch_resource": "projects/andon-live/branches/dev"}


def test_info_follows_the_endpoint_for_production(monkeypatch, make_client):
    client, _ = make_client()
    monkeypatch.setenv("LAKEBASE_ENDPOINT", "projects/andon-live/branches/production/endpoints/primary")
    assert client.get("/api/info").json()["branch"] == "production"


def test_open_stops_query_only_asks_for_open_rows(make_client):
    client, conn = make_client({"FROM andon.line_stops": [{"stop_id": 1, "status": "OPEN"}]})
    assert client.get("/api/stops").json() == [{"stop_id": 1, "status": "OPEN"}]
    assert "status = 'OPEN'" in conn.executed[0][0]


def test_raise_stop_inserts_with_bound_parameters(make_client):
    row = {"stop_id": 9, "station_id": "ST-1", "reason_code": "R1", "raised_by": "Operator", "raised_at": "2026-01-01T00:00:00Z", "status": "OPEN"}
    client, conn = make_client({"INSERT INTO andon.line_stops": [row]})
    res = client.post("/api/stops", json={"station_id": "ST-1", "reason_code": "R1"})
    assert res.status_code == 201 and res.json()["stop_id"] == 9
    sql, params = conn.executed[0]
    assert params == ("ST-1", "R1", "Operator")
    assert "ST-1" not in sql  # values are never put into the SQL text


@pytest.mark.parametrize("payload", [{}, {"station_id": "", "reason_code": "R1"}, {"station_id": "ST-1"}, {"station_id": "x" * 65, "reason_code": "R1"}])
def test_raise_stop_rejects_bad_input_without_touching_the_database(make_client, payload):
    client, conn = make_client()
    assert client.post("/api/stops", json=payload).status_code == 422
    assert conn.executed == []


def test_sql_injection_text_is_only_ever_a_parameter(make_client):
    evil = "x'; DROP TABLE andon.line_stops; --"
    client, conn = make_client({"INSERT INTO andon.line_stops": [{"stop_id": 1}]})
    client.post("/api/stops", json={"station_id": evil, "reason_code": "R1"})
    assert evil not in conn.executed[0][0] and conn.executed[0][1][0] == evil


def test_close_stop_updates_one_open_row(make_client):
    client, conn = make_client({"UPDATE andon.line_stops": [{"stop_id": 7, "status": "CLOSED", "closed_at": "2026-01-01T00:00:00Z"}]})
    res = client.post("/api/stops/7/close")
    assert res.status_code == 200 and res.json()["status"] == "CLOSED"
    sql, params = conn.executed[0]
    assert params == (7,) and "status = 'OPEN'" in sql


def test_close_stop_returns_404_when_nothing_is_open_with_that_id(make_client):
    client, _ = make_client({"UPDATE andon.line_stops": []})
    assert client.post("/api/stops/12345/close").status_code == 404


def test_close_stop_rejects_a_non_numeric_id(make_client):
    client, conn = make_client()
    assert client.post("/api/stops/abc/close").status_code == 422
    assert conn.executed == []


def test_dimension_lists_read_the_synced_tables(make_client):
    client, conn = make_client({"dim_station_synced": [{"station_id": "ST-1"}], "dim_reason_code_synced": [{"reason_code": "R1"}]})
    assert client.get("/api/stations").json() == [{"station_id": "ST-1"}]
    assert client.get("/api/reasons").json() == [{"reason_code": "R1"}]
    assert all("andon_live." in sql for sql, _ in conn.executed)


def test_pages_are_served(make_client):
    client, _ = make_client()
    assert "Operator" in client.get("/").text
    assert "Andon Live: Board" in client.get("/board").text
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/healthz").json() == {"ok": True}


# ---- db.py --------------------------------------------------------------

def test_branch_helpers():
    assert db.branch_resource(ENDPOINT) == "projects/andon-live/branches/dev"
    assert db.branch_id(ENDPOINT) == "dev"


def test_missing_endpoint_env_fails_loudly(monkeypatch):
    monkeypatch.delenv("LAKEBASE_ENDPOINT", raising=False)
    with pytest.raises(RuntimeError, match="LAKEBASE_ENDPOINT"):
        db.endpoint_name()


def test_connection_asks_for_a_fresh_token_each_time(monkeypatch):
    monkeypatch.setenv("LAKEBASE_ENDPOINT", ENDPOINT)
    calls = []

    class FakePostgres:
        def generate_database_credential(self, endpoint):
            calls.append(endpoint)
            return type("C", (), {"token": f"tok{len(calls)}"})()

    monkeypatch.setattr(db, "workspace", lambda: type("W", (), {"postgres": FakePostgres()})())
    seen = []
    monkeypatch.setattr(db.psycopg.Connection, "connect", classmethod(lambda cls, conninfo="", **kw: seen.append(kw["password"]) or object()))
    db.OAuthConnection.connect("", host="h")
    db.OAuthConnection.connect("", host="h")
    assert calls == [ENDPOINT, ENDPOINT] and seen == ["tok1", "tok2"]


def test_connection_settings_come_from_the_injected_environment(monkeypatch):
    monkeypatch.setenv("LAKEBASE_ENDPOINT", ENDPOINT)
    for k, v in dict(PGHOST="db.example", PGPORT="5433", PGDATABASE="andon", PGUSER="sp-client-id", PGSSLMODE="require").items():
        monkeypatch.setenv(k, v)
    s = db.connection_settings()
    assert (s["host"], s["port"], s["dbname"], s["user"], s["sslmode"]) == ("db.example", 5433, "andon", "sp-client-id", "require")
    assert "password" not in s


def test_pool_is_small_and_opens_lazily(monkeypatch):
    monkeypatch.setenv("LAKEBASE_ENDPOINT", ENDPOINT)
    monkeypatch.setenv("PGHOST", "db.example")
    monkeypatch.setenv("PGUSER", "u")
    pool = db.make_pool()
    assert (pool.min_size, pool.max_size) == (1, 5)
    assert pool._check is db.ConnectionPool.check_connection  # a suspended compute kills pooled connections
    assert pool.closed  # open=False: nothing connects until the app starts


# ---- source and bundle hygiene -------------------------------------------

def test_app_code_has_no_secret_and_no_hard_coded_branch():
    static_text = [f for f in (APP_DIR / "static").rglob("*") if f.suffix in {".html", ".css", ".js", ".svg"}]
    for f in [*APP_DIR.glob("*.py"), *APP_DIR.glob("*.yaml"), *static_text]:
        text = f.read_text()
        assert not re.search(r"(?i)password\s*=\s*[\"'][^\"']+[\"']", text), f
        assert "branches/dev" not in text and "branches/production" not in text, f
        assert not re.search(r"dapi[0-9a-f]{8,}", text), f


def test_app_yaml_takes_the_endpoint_from_the_postgres_resource():
    cfg = yaml.safe_load((APP_DIR / "app.yaml").read_text())
    assert cfg["env"] == [{"name": "LAKEBASE_ENDPOINT", "valueFrom": "postgres"}]
    assert cfg["command"][0] == "uvicorn"


def test_requirements_follow_the_b2_pattern():
    req = (APP_DIR / "requirements.txt").read_text().split()
    assert {"fastapi", "uvicorn", "psycopg[binary,pool]", "databricks-sdk>=0.81.0"} <= set(req)


def test_bundle_declares_one_app_bound_by_a_postgres_resource():
    app = yaml.safe_load((ROOT / "resources" / "app.yml").read_text())["resources"]["apps"]["andon_live"]
    assert app["name"] == "${var.app_name}" and app["source_code_path"] == "../app"
    assert app["resources"] == [{
        "name": "postgres",
        "postgres": {"branch": "${var.postgres_branch}", "database": "${var.postgres_database}", "permission": "CAN_CONNECT_AND_CREATE"},
    }]


def test_targets_name_and_bind_the_two_apps():
    b = yaml.safe_load((ROOT / "databricks.yml").read_text())
    dev, prod = b["targets"]["dev"]["variables"], b["targets"]["prod"]["variables"]
    assert (dev["app_name"], prod["app_name"]) == ("andon-live-dev", "andon-live")
    assert dev["postgres_branch"].endswith("/branches/dev") and prod["postgres_branch"].endswith("/branches/production")
    assert dev["postgres_database"].startswith(dev["postgres_branch"]) and prod["postgres_database"].startswith(prod["postgres_branch"])


def test_ui_is_large_and_polls_every_two_seconds():
    css = (APP_DIR / "static" / "style.css").read_text()
    assert re.search(r"font-size:\s*18px", css) and "background: var(--background)" in css
    board = (APP_DIR / "static" / "board.html").read_text()
    assert "setInterval" in board and ", 2000)" in board
    assert board.count("function renderCard") == 1 and "esc(" in board
