import io
import json
import threading
import zipfile
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.db import MIGRATIONS, connect, migrate
from app.mqtt_pub import build_messages, collect_snapshot


def _gun(http, **extra):
    payload = {"make": "Glock", "model": "19", "caliber": "9mm", "cleaning_interval": 500}
    payload.update(extra)
    return http.post("/api/firearms", json=payload).json()


def _day(http, gun_id, rounds, shot_date="2026-11-01"):
    return http.post("/api/range-days", json={"shot_date": shot_date, "guns": [{"firearm_id": gun_id, "rounds": rounds}]}).json()


def test_edit_and_delete_cleanings_recount_rounds(client):
    http, _ = client
    gun = _gun(http)
    _day(http, gun["id"], 300, "2026-11-01")
    http.post(f"/api/firearms/{gun['id']}/cleanings", json={"cleaned_at": "2026-11-02"})
    _day(http, gun["id"], 100, "2026-11-05")
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["rounds_since_cleaning"] == 100
    cid = detail["cleanings"][0]["id"]
    moved = http.patch(f"/api/cleanings/{cid}", json={"cleaned_at": "2026-10-30", "notes": "Full detail strip"}).json()
    assert moved["rounds_since_cleaning"] == 400 and moved["cleanings"][0]["notes"] == "Full detail strip"
    timed = http.patch(f"/api/cleanings/{cid}", json={"cleaned_time": "18:30"}).json()
    assert timed["cleanings"][0]["cleaned_at"] == "2026-10-30T18:30:00"
    gone = http.delete(f"/api/cleanings/{cid}").json()
    assert gone["cleanings"] == [] and gone["rounds_since_cleaning"] == 400
    assert http.delete(f"/api/cleanings/{cid}").status_code == 404


def test_cleaning_due_by_days(client):
    http, _ = client
    gun = _gun(http, cleaning_interval=None, cleaning_interval_days=30)
    long_ago = (date.today() - timedelta(days=45)).isoformat()
    http.post(f"/api/firearms/{gun['id']}/cleanings", json={"cleaned_at": long_ago})
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["cleaning_interval_days"] == 30
    assert detail["days_since_cleaning"] >= 44
    assert detail["cleaning_due"] and detail["cleaning_due_by_days"] and not detail["cleaning_due_by_rounds"]
    assert "days since cleaning" in detail["cleaning_due_reason"]
    http.post(f"/api/firearms/{gun['id']}/cleanings", json={})
    assert not http.get(f"/api/firearms/{gun['id']}").json()["cleaning_due"]
    assert http.patch(f"/api/firearms/{gun['id']}", json={"cleaning_interval_days": 0}).status_code == 400


def test_parts_use_lifetime_including_prior_and_adjustments(client):
    http, _ = client
    gun = _gun(http, prior_rounds=4000)
    part = http.post(f"/api/firearms/{gun['id']}/parts", json={"name": "Recoil spring", "interval_rounds": 5000, "rounds_on_part": 4000}).json()
    assert part["installed_at_rounds"] == 0 and part["rounds_on_part"] == 4000 and not part["due"]
    _day(http, gun["id"], 600)
    http.post(f"/api/firearms/{gun['id']}/round-adjustments", json={"rounds": 500, "happened_on": "2026-11-02", "reason": "Missed day"})
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    spring = detail["parts"][0]
    assert spring["rounds_on_part"] == 5100 and spring["due"] and spring["remaining"] == -100
    assert detail["parts_due"] == ["Recoil spring"]
    home = http.get("/api/dashboard").json()
    assert any("Replace Recoil spring" in " ".join(item.get("badges", item.get("urgent", []))) or "Replace Recoil spring" in json.dumps(item) for item in home["needs_attention"])
    replaced = http.post(f"/api/parts/{part['id']}/replace", json={"notes": "Wolff 18 lb"}).json()
    assert replaced["rounds_on_part"] == 0 and not replaced["due"]
    assert [h["rounds_used"] for h in replaced["history"]] == [0, 5100]
    old = replaced["history"][1]["id"]
    assert http.post(f"/api/parts/{part['id']}/replace", json={"installed_at_rounds": 10}).status_code == 400
    edited = http.patch(f"/api/part-installs/{old}", json={"notes": "Factory"}).json()
    assert edited["history"][1]["notes"] == "Factory"
    assert http.delete(f"/api/part-installs/{old}").status_code == 200
    only = http.get(f"/api/firearms/{gun['id']}").json()["parts"][0]["history"][0]["id"]
    assert http.delete(f"/api/part-installs/{only}").status_code == 400
    assert http.patch(f"/api/parts/{part['id']}", json={"interval_rounds": 6000}).json()["interval_rounds"] == 6000
    assert http.delete(f"/api/parts/{part['id']}").status_code == 204
    assert http.post(f"/api/firearms/{gun['id']}/parts", json={"name": ""}).status_code == 400


def test_export_restore_parts_and_old_zip(client):
    http, _ = client
    gun = _gun(http, cleaning_interval_days=60)
    part = http.post(f"/api/firearms/{gun['id']}/parts", json={"name": "Extractor", "interval_rounds": 8000}).json()
    http.post(f"/api/parts/{part['id']}/replace", json={})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert len(data["parts"]) == 1 and len(data["part_installs"]) == 2
    assert data["firearms"][0]["cleaning_interval_days"] == 60
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    assert len(http.get(f"/api/firearms/{gun['id']}").json()["parts"][0]["history"]) == 2
    for key in ("parts", "part_installs"):
        data.pop(key)
    data["firearms"] = [{k: v for k, v in row.items() if k != "cleaning_interval_days"} for row in data["firearms"]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")}).status_code == 200
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["parts"] == [] and detail["cleaning_interval_days"] is None


def test_v6_database_upgrades_to_v7_with_backup(tmp_path):
    backups = tmp_path / "backups"
    conn = connect(tmp_path / "t.db")
    migrate(conn, backups, migrations=[step for step in MIGRATIONS if step.version <= 6])
    conn.execute("INSERT INTO firearms (make, model, cleaning_interval, created_at, updated_at) VALUES ('Glock', '19', 500, 'now', 'now')")
    conn.commit()
    assert migrate(conn, backups) == MIGRATIONS[-1].version
    assert list(backups.glob("pre-migrate-v6-*.db"))
    assert tuple(conn.execute("SELECT cleaning_interval, cleaning_interval_days FROM firearms").fetchone()) == (500, None)
    assert conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0
    conn.close()


class _FakeHA(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer test-token":
            self.send_response(401); self.end_headers(); return
        if self.path == "/core/api/states/weather.home":
            body = json.dumps({"state": "partlycloudy", "attributes": {"temperature": 71.6, "temperature_unit": "°F", "wind_speed": 8.2, "wind_speed_unit": "mph", "humidity": 40}}).encode()
            self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_ha(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _FakeHA)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("SUPERVISOR_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SUPERVISOR_TOKEN", "test-token")
    yield
    server.shutdown()


def test_weather_autofill_from_entity(client, fake_ha, monkeypatch):
    http, _ = client
    http.app.state.settings.weather_entity = "weather.home"
    info = http.get("/api/weather").json()
    assert info == {"configured": True, "weather": "72°F, Partly cloudy, wind 8 mph, 40% humidity", "status": "ok"}
    gun = _gun(http)
    today = date.today().isoformat()
    day = http.post("/api/range-days", json={"shot_date": today, "guns": [{"firearm_id": gun["id"], "rounds": 10}]}).json()
    assert day["weather"].startswith("72°F")
    typed = http.post("/api/range-days", json={"shot_date": today, "weather": "Hot", "guns": [{"firearm_id": gun["id"], "rounds": 10}]}).json()
    assert typed["weather"] == "Hot"
    past = _day(http, gun["id"], 10, "2026-01-01")
    assert past["weather"] == ""
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"]}]}).json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 15})
    ended = http.post(f"/api/sessions/{sid}/end", json={}).json()
    assert ended["weather"].startswith("72°F")


def test_weather_degrades_gracefully(client, fake_ha, monkeypatch):
    http, _ = client
    gun = _gun(http)
    today = date.today().isoformat()
    http.app.state.settings.weather_entity = ""
    assert http.get("/api/weather").json() == {"configured": False, "weather": None, "status": "off"}
    http.app.state.settings.weather_entity = "weather.missing"
    assert http.get("/api/weather").json()["status"] == "entity not found"
    day = http.post("/api/range-days", json={"shot_date": today, "guns": [{"firearm_id": gun["id"], "rounds": 10}]})
    assert day.status_code == 201 and day.json()["weather"] == ""
    http.app.state.settings.weather_entity = "not an entity"
    assert http.get("/api/weather").json()["weather"] is None
    monkeypatch.setenv("SUPERVISOR_URL", "http://127.0.0.1:9")
    http.app.state.settings.weather_entity = "weather.home"
    assert http.get("/api/weather").json()["status"] == "Home Assistant not reachable"
    monkeypatch.delenv("SUPERVISOR_TOKEN")
    assert http.get("/api/weather").json()["status"] == "Home Assistant API not available"


def test_range_nudge_sensor(client):
    http, data = client
    bag = http.post("/api/locations", json={"name": "Range bag", "kind": "bag"}).json()
    gun = _gun(http, location_id=bag["id"], serial="SECRET-123")
    conn = connect(data / "range_assistant.db")
    try:
        snap = collect_snapshot(conn, date.today(), 90)
    finally:
        conn.close()
    assert snap["nudge"]["bag_gun_count"] == 1
    assert snap["nudge"]["message"] == "Range Mode is ready · 1 gun in your range bag"
    assert "Range bag" not in json.dumps(snap["nudge"]) and "Glock" not in json.dumps(snap["nudge"])
    messages = dict(build_messages(snap))
    config = json.loads(messages["homeassistant/sensor/range_assistant/ra_range_nudge/config"])
    assert config["json_attributes_topic"] == "range_assistant/collection/range_nudge/attributes"
    attrs = json.loads(messages["range_assistant/collection/range_nudge/attributes"])
    assert attrs["session_active"] is False
    assert all("SECRET-123" not in value for value in messages.values())
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"]}]}).json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 15})
    conn = connect(data / "range_assistant.db")
    try:
        assert collect_snapshot(conn, date.today(), 90)["nudge"]["message"] == "Range session running · 15 rounds"
    finally:
        conn.close()
