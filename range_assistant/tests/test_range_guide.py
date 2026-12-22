"""Range Guide: migration, plan CRUD, add-to-plan, checklist, export/restore, and the Range Mode plan lookup."""

import io
import json
import zipfile
from datetime import datetime, timedelta

from app import range_guide
from tests.test_loaners import _gun, _loaner

# Always in the future, so "upcoming" never goes stale as the calendar moves on.
SOON = (datetime.now().astimezone().date() + timedelta(days=30)).isoformat()


def _plan(http, **extra):
    payload = {"plan_date": SOON, "location": "North Range", "goals": "Group test", "notes": "Bring 9mm", "firearm_ids": []}
    payload.update(extra)
    response = http.post("/api/range-plans", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_migration_v12_backs_up_first_and_is_additive(tmp_path):
    from app.db import MIGRATIONS, connect, current_version, migrate

    conn = connect(tmp_path / "d.db")
    backups = tmp_path / "backups"
    migrate(conn, backups, migrations=[m for m in MIGRATIONS if m.version <= 11])
    conn.execute("INSERT INTO range_sessions (status, started_at, location, created_at) VALUES ('active', 't', 'R', 'n')")
    assert migrate(conn, backups) == current_version(conn) >= 12
    assert list(backups.glob("pre-migrate-v11-*.db"))
    assert conn.execute("SELECT plan_id FROM range_sessions").fetchone()[0] is None
    for table in ("range_plans", "range_plan_guns", "range_plan_todos", "range_plan_checks"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert migrate(conn, backups) == current_version(conn)  # a rerun changes nothing


def test_feature_switch_defaults_on_and_gates_the_api(client):
    http, _ = client
    items = {f["id"]: f for f in http.get("/api/features").json()["features"]}
    assert items["range_guide"]["enabled"] is True
    assert http.patch("/api/features", json={"range_guide": False}).status_code == 200
    assert http.get("/api/range-plans").status_code == 404
    assert http.get("/api/range-guide").status_code == 404
    http.patch("/api/features", json={"range_guide": True})
    assert http.get("/api/range-plans").status_code == 200


def test_guide_hides_callouts_for_disabled_features(client):
    http, _ = client

    def features_in_callouts():
        guide = http.get("/api/range-guide").json()
        return {call["text"] for section in guide["sections"] for item in section["items"] for call in item["app"]}

    ids = {item["id"] for section in http.get("/api/range-guide").json()["sections"] for item in section["items"]}
    assert {"drill.dot", "drill.bill", "drill.5x5", "drill.group"} <= ids
    before = features_in_callouts()
    assert any("Loaner button" in text for text in before)
    http.patch("/api/features", json={"loaners": False, "ammo": False, "malfunctions": False, "maintenance": False})
    after = features_in_callouts()
    assert not any("Loaner button" in t or "Ammo tracking" in t or "Maintenance reminders" in t or "Log a malfunction" in t for t in after)
    assert any("Range Mode counts" in t for t in after)  # core callouts stay


def test_plan_crud_and_listing(client):
    http, _ = client
    gun = _gun(http)
    plan = _plan(http, firearm_ids=[gun["id"]])
    assert plan["guns"][0]["firearm_id"] == gun["id"] and plan["location"] == "North Range"
    assert http.post("/api/range-plans", json={"plan_date": "nope"}).status_code == 400
    assert http.post("/api/range-plans", json={"plan_date": SOON, "firearm_ids": [999]}).status_code == 404
    updated = http.patch(f"/api/range-plans/{plan['id']}", json={"goals": "Slow fire", "location": "Indoor"}).json()
    assert updated["goals"] == "Slow fire" and updated["notes"] == "Bring 9mm"
    old = _plan(http, plan_date="2020-01-01")
    upcoming = [p["id"] for p in http.get("/api/range-plans?when=upcoming").json()]
    past = [p["id"] for p in http.get("/api/range-plans?when=past").json()]
    assert plan["id"] in upcoming and old["id"] in past and old["id"] not in upcoming
    assert http.get("/api/range-plans?when=bogus").status_code == 400
    assert http.delete(f"/api/range-plans/{plan['id']}").status_code == 204
    assert http.get(f"/api/range-plans/{plan['id']}").status_code == 404


def test_add_to_plan_from_guide_and_custom_todos(client):
    http, _ = client
    plan = _plan(http)
    first = http.post(f"/api/range-plans/{plan['id']}/todos", json={"source_key": "drill.bill"}).json()
    assert first["kind"] == "drill" and first["title"] == "Bill Drill" and first["already"] is False
    again = http.post(f"/api/range-plans/{plan['id']}/todos", json={"source_key": "drill.bill"}).json()
    assert again["id"] == first["id"] and again["already"] is True
    assert http.post(f"/api/range-plans/{plan['id']}/todos", json={"source_key": "safety.rules"}).status_code == 400  # not plannable
    assert http.post(f"/api/range-plans/{plan['id']}/todos", json={"source_key": "nope.nope"}).status_code == 400
    mine = http.post(f"/api/range-plans/{plan['id']}/todos", json={"title": "Test new holster"}).json()
    assert mine["kind"] == "todo"
    edited = http.patch(f"/api/range-plans/{plan['id']}/todos/{mine['id']}", json={"title": "Try holster", "detail": "OWB", "done": True}).json()
    assert (edited["title"], edited["detail"], edited["done"]) == ("Try holster", "OWB", True)
    assert http.delete(f"/api/range-plans/{plan['id']}/todos/{mine['id']}").status_code == 204
    titles = [t["title"] for t in http.get(f"/api/range-plans/{plan['id']}").json()["todos"]]
    assert titles == ["Bill Drill"]


def test_checklist_defaults_guns_mags_and_persistence(client):
    http, _ = client
    one, two = _gun(http), _gun(http, model="43", serial="SN-2")
    plan = _plan(http, firearm_ids=[one["id"], two["id"]])
    labels = [c["label"] for c in plan["checks"]]
    for _key, label in range_guide.DEFAULT_CHECKLIST:
        assert label in labels
    assert labels.count("Pack Glock 19") == 1 and "Load mags for Glock 19" in labels and "Load mags for Glock 43" in labels
    pid = plan["id"]
    box = next(c for c in plan["checks"] if c["label"] == "Rag")
    assert http.patch(f"/api/range-plans/{pid}/checks/{box['id']}", json={"checked": True}).json()["checked"] is True
    extra = http.post(f"/api/range-plans/{pid}/checks", json={"label": "Water"}).json()
    assert extra["kind"] == "custom"
    # dropping a gun removes only its own items; checked state survives other edits
    http.patch(f"/api/range-plans/{pid}", json={"firearm_ids": [one["id"]]})
    now = http.get(f"/api/range-plans/{pid}").json()
    now_labels = [c["label"] for c in now["checks"]]
    assert "Load mags for Glock 43" not in now_labels and "Load mags for Glock 19" in now_labels and "Water" in now_labels
    assert next(c for c in now["checks"] if c["label"] == "Rag")["checked"] is True
    assert http.delete(f"/api/range-plans/{pid}/checks/{extra['id']}").status_code == 204
    assert http.patch(f"/api/range-plans/{pid}/checks/99999", json={"checked": True}).status_code == 404


def test_range_mode_finds_todays_plan_and_links_the_session(client):
    http, _ = client
    gun = _gun(http)
    loaner = _loaner(http)
    today = _plan(http, plan_date="2026-12-12", firearm_ids=[gun["id"]])
    _plan(http, plan_date="2026-12-30")
    assert http.get("/api/range-plans/today?today=2026-12-12").json()["plan"]["id"] == today["id"]
    assert http.get("/api/range-plans/today?today=2026-12-11").json()["plan"]["id"] == today["id"]  # the day before counts (within one day)
    assert http.get("/api/range-plans/today?today=2026-12-10").json()["plan"] is None
    assert http.get("/api/range-plans/today?today=2026-12-14").json()["plan"] is None
    session = http.post("/api/sessions", json={"plan_id": today["id"], "guns": [gun["id"], loaner["id"]], "location": "R"})
    assert session.status_code == 201 and session.json()["plan_id"] == today["id"]
    assert http.post("/api/sessions", json={"plan_id": 9999, "guns": [gun["id"]]}).status_code in (400, 409)
    sid = session.json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 10})
    day = http.post(f"/api/sessions/{sid}/end", json={}).json()
    done = http.get(f"/api/range-plans/{today['id']}").json()
    assert done["range_day_id"] == day["id"]
    assert http.get("/api/range-plans/today?today=2026-12-12").json()["plan"] is None  # already shot


def test_export_restore_keeps_plans_and_old_zips_restore(client):
    http, _ = client
    gun = _gun(http)
    plan = _plan(http, firearm_ids=[gun["id"]])
    http.post(f"/api/range-plans/{plan['id']}/todos", json={"source_key": "drill.dot"})
    box = plan["checks"][0]
    http.patch(f"/api/range-plans/{plan['id']}/checks/{box['id']}", json={"checked": True})
    session = http.post("/api/sessions", json={"plan_id": plan["id"], "guns": [gun["id"]]}).json()
    http.post(f"/api/sessions/{session['id']}/taps", json={"firearm_id": gun["id"], "delta": 5})
    http.post(f"/api/sessions/{session['id']}/end", json={})
    blob = http.get("/api/export").content
    http.delete(f"/api/range-plans/{plan['id']}")
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    back = http.get(f"/api/range-plans/{plan['id']}").json()
    assert [t["title"] for t in back["todos"]] == ["Dot Torture"]
    assert any(c["checked"] for c in back["checks"]) and back["guns"][0]["firearm_id"] == gun["id"] and back["range_day_id"]

    src = zipfile.ZipFile(io.BytesIO(blob))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            raw = src.read(item.filename)
            if item.filename.endswith(".json"):
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = None
                if isinstance(data, dict):
                    tables = data.get("tables", data)
                    for name in ("range_plans", "range_plan_guns", "range_plan_todos", "range_plan_checks"):
                        tables.pop(name, None)
                    for row in tables.get("range_sessions", []):
                        row.pop("plan_id", None)
                    raw = json.dumps(data).encode()
            dst.writestr(item, raw)
    assert http.post("/api/import", files={"file": ("old.zip", out.getvalue(), "application/zip")}).status_code == 200
    assert http.get("/api/range-plans?when=all").json() == []


def test_range_guide_migration_is_v14_after_price_watch_and_applies_on_a_v13_database(tmp_path):
    from app.db import MIGRATIONS, connect, current_version, migrate

    assert [m.version for m in MIGRATIONS] == list(range(1, len(MIGRATIONS) + 1))
    assert MIGRATIONS[-1].version >= 14
    conn = connect(tmp_path / "d.db")
    backups = tmp_path / "backups"
    migrate(conn, backups, migrations=[m for m in MIGRATIONS if m.version <= 13])
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"attention_dismissals", "price_history", "price_alerts"} <= tables and "range_plans" not in tables
    assert migrate(conn, backups, migrations=[m for m in MIGRATIONS if m.version <= 14]) == current_version(conn) == 14
    assert list(backups.glob("pre-migrate-v13-*.db"))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"attention_dismissals", "price_history", "price_alerts", "range_plans", "range_plan_checks"} <= tables
