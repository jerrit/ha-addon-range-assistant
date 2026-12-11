import io
import json
import zipfile
from datetime import date

from app.db import connect, migrate
from app.mqtt_pub import build_messages, collect_snapshot


def _gun(http, **extra):
    payload = {"make": "Glock", "model": "19", "caliber": "9mm", "serial": "SN-RM-1", "cleaning_interval": 500}
    payload.update(extra)
    return http.post("/api/firearms", json=payload).json()


def _ammo(http, quantity=1000):
    return http.post("/api/ammo", json={"caliber": "9mm", "brand": "Federal", "load": "115gr FMJ", "quantity": quantity}).json()


def test_magazines_and_quick_buttons(client):
    http, _ = client
    gun = _gun(http)
    mag = http.post(f"/api/firearms/{gun['id']}/magazines", json={"capacity": 15, "count": 4, "label": "OEM"})
    assert mag.status_code == 201, mag.text
    http.post(f"/api/firearms/{gun['id']}/magazines", json={"capacity": 17, "count": 2})
    assert http.post(f"/api/firearms/{gun['id']}/magazines", json={"capacity": 0}).status_code == 400
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert [(m["capacity"], m["count"]) for m in detail["magazines"]] == [(15, 4), (17, 2)]
    assert detail["quick_buttons"] == [1, 5, 10, -1]
    assert http.patch(f"/api/magazines/{mag.json()['id']}", json={"count": 5}).json()["count"] == 5
    assert http.put(f"/api/firearms/{gun['id']}/quick-buttons", json={"buttons": [1, 3, -1]}).json() == {"buttons": [1, 3, -1], "custom": True}
    assert http.put("/api/settings/quick-buttons", json={"buttons": [2, 20]}).json()["buttons"] == [2, 20]
    other = _gun(http, serial="SN-RM-2")
    assert http.get(f"/api/firearms/{other['id']}").json()["quick_buttons"] == [2, 20]
    assert http.put(f"/api/firearms/{gun['id']}/quick-buttons", json={"buttons": None}).json()["custom"] is False
    assert http.delete(f"/api/magazines/{mag.json()['id']}").status_code == 204


def test_taps_persist_and_undo(client):
    http, _ = client
    gun = _gun(http)
    ammo = _ammo(http)
    session = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"], "ammo_id": ammo["id"]}], "location": "Demo Range"})
    assert session.status_code == 201, session.text
    sid = session.json()["id"]
    assert http.post("/api/sessions", json={"guns": [gun["id"]]}).status_code == 409
    for delta in (15, 15, 5):
        http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": delta})
    state = http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "kind": "malfunction", "type": "fte", "notes": "Limp wrist"}).json()
    assert state["guns"][0]["rounds"] == 35
    assert state["guns"][0]["malfunction_count"] == 1
    assert state["guns"][0]["ammo_on_hand"] == 965
    # A fresh read (reload / phone lock) sees the same session.
    resumed = http.get("/api/sessions/active").json()["session"]
    assert resumed["id"] == sid and resumed["total_rounds"] == 35 and resumed["total_malfunctions"] == 1
    undone = http.post(f"/api/sessions/{sid}/undo").json()
    assert undone["total_malfunctions"] == 0 and undone["total_rounds"] == 35
    undone = http.post(f"/api/sessions/{sid}/undo").json()
    assert undone["total_rounds"] == 30
    assert http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": -31}).status_code == 400
    assert http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": 999, "delta": 1}).status_code == 400
    # Ammo can be changed mid-session.
    assert http.patch(f"/api/sessions/{sid}/guns/{gun['id']}", json={"ammo_id": None}).json()["guns"][0]["ammo_id"] is None


def test_end_session_becomes_range_day_and_ammo_reverses(client):
    http, _ = client
    glock = _gun(http)
    ruger = _gun(http, make="Ruger", model="10/22", caliber=".22 LR", serial="SN-RM-3")
    ammo = _ammo(http)
    http.post(f"/api/firearms/{glock['id']}/cleanings", json={"cleaned_at": "2020-01-01"})
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": glock["id"], "ammo_id": ammo["id"]}, {"firearm_id": ruger["id"]}]}).json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": glock["id"], "delta": 100})
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": glock["id"], "kind": "malfunction", "type": "light_strike"})
    assert http.post(f"/api/sessions/{sid}/end", json={}).status_code == 200
    day = http.get("/api/range-days").json()[0]
    detail = http.get(f"/api/range-days/{day['id']}").json()
    # Ruger fired nothing and had no malfunctions, so it is left off.
    assert [(g["firearm_id"], g["rounds"], g["ammo_id"]) for g in detail["guns"]] == [(glock["id"], 100, ammo["id"])]
    assert detail["guns"][0]["malfunctions"][0]["type"] == "light_strike"
    assert detail["time_explicit"] is True
    assert http.get("/api/sessions/active").json()["session"] is None
    assert http.post(f"/api/sessions/{sid}/end", json={}).status_code == 409
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 900
    gun = http.get(f"/api/firearms/{glock['id']}").json()
    assert gun["rounds_since_cleaning"] == 100 and gun["malfunction_count"] == 1

    http.patch(f"/api/range-days/{day['id']}", json={"guns": [{"firearm_id": glock["id"], "rounds": 60}]})
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 940
    http.delete(f"/api/range-days/{day['id']}")
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 1000
    assert http.get(f"/api/firearms/{glock['id']}").json()["malfunction_count"] == 0


def test_empty_session_cannot_end_but_can_be_discarded(client):
    http, _ = client
    gun = _gun(http)
    sid = http.post("/api/sessions", json={"guns": [gun["id"]]}).json()["id"]
    assert http.post(f"/api/sessions/{sid}/end", json={}).status_code == 400
    assert http.delete(f"/api/sessions/{sid}").status_code == 204
    assert http.get("/api/sessions/active").json()["session"] is None
    assert http.get("/api/range-days").json() == []


def test_export_restores_mags_sessions_and_malfunctions(client):
    http, _ = client
    gun = _gun(http)
    http.post(f"/api/firearms/{gun['id']}/magazines", json={"capacity": 15, "count": 4})
    http.put(f"/api/firearms/{gun['id']}/quick-buttons", json={"buttons": [1, 15]})
    sid = http.post("/api/sessions", json={"guns": [gun["id"]]}).json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "kind": "malfunction", "type": "ftf"})
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 30})
    http.post(f"/api/sessions/{sid}/end", json={})
    live = http.post("/api/sessions", json={"guns": [gun["id"]]}).json()["id"]
    http.post(f"/api/sessions/{live}/taps", json={"firearm_id": gun["id"], "delta": 7})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    for table in ("magazines", "range_sessions", "range_session_guns", "range_session_taps", "malfunctions"):
        assert data[table], table
    restored = http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")})
    assert restored.status_code == 200, restored.text
    assert http.get("/api/sessions/active").json()["session"]["total_rounds"] == 7
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["magazines"][0]["capacity"] == 15
    assert detail["quick_buttons"] == [1, 15]
    assert detail["malfunction_count"] == 1


def test_mqtt_session_and_malfunction_sensors(client):
    http, data_dir = client
    gun = _gun(http)
    sid = http.post("/api/sessions", json={"guns": [gun["id"]]}).json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "kind": "malfunction", "type": "other", "notes": "secret note"})
    conn = connect(data_dir / "range_assistant.db")
    messages = dict(build_messages(collect_snapshot(conn, date(2026, 12, 11), 90)))
    conn.close()
    assert messages["range_assistant/collection/session_active"] == "on"
    assert messages[f"range_assistant/firearm/{gun['id']}/malfunctions"] == "1"
    assert "secret note" not in json.dumps(messages)
    assert "SN-RM-1" not in json.dumps(messages)


def test_v4_database_upgrades_to_v5_with_backup(tmp_path):
    from app.db import MIGRATIONS

    backups = tmp_path / "backups"
    conn = connect(tmp_path / "t.db")
    migrate(conn, backups, migrations=[step for step in MIGRATIONS if step.version <= 4])
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('CZ', 'P-10', 'now', 'now')")
    conn.commit()
    assert migrate(conn, backups) == MIGRATIONS[-1].version
    assert list(backups.glob("pre-migrate-v4-*.db"))
    row = conn.execute("SELECT make, status, quick_buttons FROM firearms").fetchone()
    assert tuple(row) == ("CZ", "owned", None)
    assert conn.execute("SELECT COUNT(*) FROM magazines").fetchone()[0] == 0
    conn.close()


def test_session_without_any_ammo_lots(client):
    http, _ = client
    gun = _gun(http)
    assert http.get("/api/ammo").json() == []
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"], "ammo_id": None}]}).json()["id"]
    for delta in (15, 15, 1):
        response = http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": delta})
        assert response.status_code == 200
    state = response.json()
    assert state["guns"][0]["rounds"] == 31 and state["guns"][0]["ammo_on_hand"] is None
    day = http.post(f"/api/sessions/{sid}/end", json={}).json()
    assert day["guns"][0]["ammo_id"] is None and day["total_rounds"] == 31
    home = http.get("/api/dashboard").json()
    assert not any(item["type"] == "ammo" for item in home["needs_attention"])
    assert home["ammo_on_hand"] == 0


def test_lot_that_runs_out_clamps_at_zero_and_keeps_counting(client):
    http, _ = client
    gun = _gun(http)
    ammo = _ammo(http, quantity=20)
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"], "ammo_id": ammo["id"]}]}).json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 15})
    state = http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 15}).json()
    assert state["guns"][0]["rounds"] == 30
    assert state["guns"][0]["ammo_on_hand"] == 0 and state["guns"][0]["ammo_count_off"] is True
    http.post(f"/api/sessions/{sid}/end", json={})
    line = http.get(f"/api/ammo/{ammo['id']}").json()
    assert line["on_hand"] == 0 and line["count_may_be_off"] is True
    # Recording a real count fixes it.
    fixed = http.post(f"/api/ammo/{ammo['id']}/adjust", json={"count": 100}).json()
    assert fixed["on_hand"] == 100 and fixed["count_may_be_off"] is False
