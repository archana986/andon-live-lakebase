"""Restyle: design rules for the app UI, plus the new endpoints (/api/status, /api/summary, undo). No network."""
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
STATIC = APP_DIR / "static"
sys.path.insert(0, str(APP_DIR))

import app as andon_app  # noqa: E402
import psycopg  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from test_wp5_app import ENDPOINT, FakeConn  # noqa: E402

UI_FILES = [STATIC / "style.css", STATIC / "shell.js", STATIC / "board.html", STATIC / "operator.html", STATIC / "icons.svg"]
COLOR_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|\b(?:white|black|red|green|blue|orange|yellow|gray|grey)\b\s*[;,)}]")


def css_without_root():
    css = (STATIC / "style.css").read_text()
    return re.sub(r":root\s*\{.*?\n\}", "", css, flags=re.S)


# ---- design tokens, fonts, icons ---------------------------------------------------------

def test_raw_colors_live_only_in_root():
    outside = css_without_root()
    assert COLOR_LITERAL.findall(outside) == []
    assert re.search(r":root\s*\{[^}]*--destructive:\s*#", (STATIC / "style.css").read_text())


@pytest.mark.parametrize("name", ["shell.js", "board.html", "operator.html", "icons.svg"])
def test_no_raw_colors_in_markup_or_script(name):
    assert COLOR_LITERAL.findall((STATIC / name).read_text()) == []


def test_pages_have_no_inline_style_blocks_or_color_styles():
    for name in ("board.html", "operator.html"):
        html = (STATIC / name).read_text()
        assert "<style" not in html
        for style in re.findall(r'style="([^"]*)"', html):
            assert set(re.findall(r"([\w-]+)\s*:", style)) <= {"--p"}, style


def test_font_is_bundled_not_fetched():
    css = (STATIC / "style.css").read_text()
    assert "@font-face" in css and "/static/fonts/dm-sans-latin-wght-normal.woff2" in css
    assert (STATIC / "fonts" / "dm-sans-latin-wght-normal.woff2").stat().st_size > 10_000
    assert "Open Font License" in (STATIC / "fonts" / "OFL.txt").read_text()
    for f in UI_FILES:
        assert not re.search(r"googleapis|gstatic|cdn\.|https?://(?!www\.w3\.org)", f.read_text()), f


EMOJI = re.compile("[\u2190-\u21ff\u2300-\u23ff\u2600-\u27bf\u2b00-\u2bff\U0001f000-\U0001faff\ufe0f]")


def test_no_emoji_or_pictograph_characters():
    for f in [*UI_FILES, APP_DIR / "app.py"]:
        assert EMOJI.findall(f.read_text()) == [], f


def test_every_icon_used_exists_in_the_sprite():
    sprite = set(re.findall(r'<symbol id="i-([\w-]+)"', (STATIC / "icons.svg").read_text()))
    used = set()
    for name in ("board.html", "operator.html", "shell.js"):
        text = (STATIC / name).read_text()
        for call in re.findall(r"icon\(([^)]*)\)", text):  # icon("x"), icon(prod ? "a" : "b")
            used |= set(re.findall(r'"([a-z]+)"', call))
        for block in re.findall(r"const (?:REASON_ICON|CATEGORY_ICON|LINE_ICON) = \{([^}]*)\}", text):
            used |= set(re.findall(r':\s*"([a-z]+)"', block))
        for line in text.splitlines():
            if "_ICON[" in line:  # fallbacks such as: LINE_ICON[r.line] || "cell"
                used |= set(re.findall(r'\|\|\s*"([a-z]+)"', line))
    assert {"bot", "pkg", "search", "shield", "swap", "chain", "cell", "car", "user", "dots", "check", "beacon", "code", "monitor", "undo", "alert"} <= used
    assert used <= sprite, used - sprite


def test_motion_and_projector_rules_exist():
    css = (STATIC / "style.css").read_text()
    assert "@media (prefers-reduced-motion: reduce)" in css and "animation: none !important" in css
    assert "body.projector" in css and "body.nonprod::after" in css and "attr(data-watermark)" in css
    for state in (".card.acked", ".card.old", ".card.new", ".btn-ack .new"):
        assert state in css
    assert "max-width: 1000px" in css  # still usable at 150% browser zoom on a 1280 px screen


# ---- the page code -----------------------------------------------------------------------

def test_render_card_is_one_function_and_escapes_values():
    board = (STATIC / "board.html").read_text()
    assert board.count("function renderCard") == 1
    block = board[board.index("function renderCard"):board.index("async function loadNames")]
    for field in ("s.stop_id", "s.raised_by", "s.station_id", "s.reason_code"):
        assert f"esc({field}" in block or f"esc(stationNames[{field}] || {field})" in block or f"esc(reasonNames[{field}] || {field})" in block, field


def test_operator_page_has_progress_actionbar_and_undo():
    html = (STATIC / "operator.html").read_text()
    for needle in ('class="progress"', 'class="actionbar"', 'id="raise"', 'method: "DELETE"', "left = 10", "Undo ("):
        assert needle in html, needle


def test_both_pages_load_the_shell_and_name_their_page():
    for name, page in (("board.html", "board"), ("operator.html", "operator")):
        html = (STATIC / name).read_text()
        assert f'data-page="{page}"' in html and '<script src="/static/shell.js"></script>' in html


def test_inline_scripts_parse():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    for name in ("board.html", "operator.html"):
        html = (STATIC / name).read_text()
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
        for i, code in enumerate(scripts):
            out = subprocess.run([node, "--check", "--input-type=commonjs", "-"], input=code, text=True, capture_output=True)
            assert out.returncode == 0, f"{name} script {i}: {out.stderr}"
    shell = subprocess.run([node, "--check", str(STATIC / "shell.js")], text=True, capture_output=True)
    assert shell.returncode == 0, shell.stderr


# ---- shift and endpoints -----------------------------------------------------------------

@pytest.mark.parametrize("utc, name, start_local", [
    ("2026-11-23T14:00:00+00:00", "A", "2026-11-23 06:00"),  # 08:00 in Chicago
    ("2026-11-23T20:00:00+00:00", "B", "2026-11-23 14:00"),  # 14:00 local sharp: B begins
    ("2026-11-24T03:30:00+00:00", "B", "2026-11-23 14:00"),  # 21:30 local: still B
])
def test_current_shift_day_and_evening(utc, name, start_local):
    got_name, start = andon_app.current_shift(datetime.fromisoformat(utc), "America/Chicago")
    assert got_name == name and start.strftime("%Y-%m-%d %H:%M") == start_local


@pytest.mark.parametrize("utc, name, start_local", [
    ("2026-11-24T04:00:00+00:00", "C", "2026-11-23 22:00"),  # 22:00 local sharp
    ("2026-11-24T08:00:00+00:00", "C", "2026-11-23 22:00"),  # 02:00 after midnight: C started yesterday
    ("2026-11-24T12:00:00+00:00", "A", "2026-11-24 06:00"),  # 06:00 local sharp
])
def test_current_shift_night_shift_started_yesterday(utc, name, start_local):
    got_name, start = andon_app.current_shift(datetime.fromisoformat(utc), "America/Chicago")
    assert got_name == name and start.strftime("%Y-%m-%d %H:%M") == start_local


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LAKEBASE_ENDPOINT", ENDPOINT)
    made = {}

    def _make(rows=None):
        conn = FakeConn(rows)
        andon_app.app.dependency_overrides[andon_app.get_conn] = lambda: conn
        made["conn"] = conn
        return TestClient(andon_app.app), conn

    yield _make
    andon_app.app.dependency_overrides.clear()


NOW = datetime(2026, 11, 23, 22, 40, tzinfo=timezone.utc)


def test_summary_reports_the_four_kpis_with_a_computed_at(client):
    c, conn = client({
        "FILTER (WHERE l.status": [{"open_count": 5, "oldest_open_minutes": 23, "acknowledged": 1, "closed_this_shift": 12, "computed_at": NOW}],
        "ORDER BY raised_at ASC": [{"station_id": "BS-03"}],
    })
    body = c.get("/api/summary").json()
    assert (body["open"], body["oldest_open_minutes"], body["oldest_open_station_id"]) == (5, 23, "BS-03")
    assert (body["acknowledged"], body["closed_this_shift"], body["target_minutes"]) == (1, 12, 15)
    assert body["computed_at"].startswith("2026-11-23T22:40") and body["shift"] in {"A", "B", "C"}
    sql, params = conn.executed[0]
    assert "to_jsonb(l) ->> 'acknowledged_at'" in sql  # valid before and after migration 002
    assert params[0].tzinfo is not None  # shift start is an aware timestamp


def test_summary_with_nothing_open(client):
    c, _ = client({"FILTER (WHERE l.status": [{"open_count": 0, "oldest_open_minutes": 0, "acknowledged": 0, "closed_this_shift": 0, "computed_at": NOW}]})
    body = c.get("/api/summary").json()
    assert body["open"] == 0 and body["oldest_open_station_id"] is None


def test_status_reports_branch_schema_and_postgres(client):
    c, _ = client({
        "current_setting('server_version')": [{"postgres_version": "17.4"}],
        "FROM andon.schema_migrations": [{"version": "001", "applied_at": NOW, "age_minutes": Decimal("12.5")}],
    })
    body = c.get("/api/status").json()
    assert body["branch"] == "dev" and body["schema_version"] == "001" and body["postgres_version"] == "17.4"
    assert body["auth"] == "OAuth" and body["schema_age_minutes"] == 12.5 and body["plant"] == "Plant 1"


def test_status_still_answers_when_the_role_cannot_read_the_ledger(client, monkeypatch):
    c, conn = client({"current_setting('server_version')": [{"postgres_version": "17.4"}]})
    real_execute = conn.cursor().__class__.execute

    def execute(self, sql, params=None):
        if "schema_migrations" in sql:
            raise psycopg.errors.InsufficientPrivilege("permission denied for table schema_migrations")
        return real_execute(self, sql, params)

    monkeypatch.setattr(conn.cursor().__class__, "execute", execute)
    body = c.get("/api/status").json()
    assert body["schema_version"] is None and body["postgres_version"] == "17.4"
    assert conn.rolled_back is True


def test_withdraw_calls_only_the_function_never_a_table_delete(client):
    c, conn = client({"andon.withdraw_stop": [{"withdrawn": True}]})
    res = c.delete("/api/stops/42")
    assert res.status_code == 200 and res.json() == {"stop_id": 42, "withdrawn": True}
    sql, params = conn.executed[0]
    assert sql == "SELECT andon.withdraw_stop(%s) AS withdrawn" and params == (42,)
    assert "DELETE FROM" not in sql


def test_withdraw_says_too_late_when_the_function_refuses(client):
    c, _ = client({"andon.withdraw_stop": [{"withdrawn": False}]})
    res = c.delete("/api/stops/42")
    assert res.status_code == 409 and "Too late" in res.json()["detail"]


def test_withdraw_rejects_a_non_numeric_id_without_touching_the_database(client):
    c, conn = client()
    assert c.delete("/api/stops/abc").status_code == 422 and conn.executed == []
