"""1.8.0 Features page: switches, hidden data and endpoints, background work, backups."""
import io
import json
import re
import threading
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import features, recalls
from app.db import connect, migrate
from app.main import create_app
from app.mqtt_pub import build_messages, collect_snapshot

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"


def _off(http, *ids):
    response = http.patch("/api/features", json={key: False for key in ids})
    assert response.status_code == 200, response.text
    return response.json()


def _on(http, *ids):
    response = http.patch("/api/features", json={key: True for key in ids})
    assert response.status_code == 200, response.text
    return response.json()


def _state(http):
    return {item["id"]: item["enabled"] for item in http.get("/api/features").json()["features"]}


def _conn(http):
    return connect(http.app.state.settings.db_path)


def _ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def _gun(http, **extra):
    payload = {"make": "Ruger", "model": "LCP", "serial": "SN-FEAT-1", "caliber": ".380", "cleaning_interval": 50}
    payload.update(extra)
    return http.post("/api/firearms", json=payload).json()


# --- the switches themselves --------------------------------------------------

def test_every_feature_defaults_to_on_with_a_description(client):
    http, _ = client
    data = http.get("/api/features").json()
    assert [item["id"] for item in data["features"]] == list(features.IDS)
    assert len(data["features"]) == 12 and all(item["enabled"] for item in data["features"])
    assert all(item["name"] and item["description"] and "\n" not in item["description"] for item in data["features"])
    assert set(item["group"] for item in data["features"]) == set(data["groups"])
    assert http.get("/api/prefs").json()["features"] == {key: True for key in features.IDS}


def test_switches_persist_across_a_restart_and_need_no_migration(client, monkeypatch):
    http, data = client
    _off(http, "wishlist", "trackers")
    assert _state(http)["wishlist"] is False and _state(http)["ammo"] is True
    monkeypatch.setenv("DATA_DIR", str(data))
    with TestClient(create_app()) as again:
        assert _state(again)["wishlist"] is False and _state(again)["trackers"] is False and _state(again)["ammo"] is True
    conn = _conn(http)
    rows = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM app_settings WHERE key LIKE 'feature.%'")}
    conn.close()
    assert rows == {"feature.wishlist": "0", "feature.trackers": "0"}


def test_switch_validation_changes_nothing_when_one_value_is_bad(client):
    http, _ = client
    assert http.patch("/api/features", json={"wishlist": False, "nope": True}).status_code == 400
    assert http.patch("/api/features", json={"wishlist": "no"}).status_code == 400
    assert http.patch("/api/features", json={}).status_code == 400
    assert all(_state(http).values())


def test_turning_a_feature_back_on_restores_everything(client):
    http, _ = client
    wish = http.post("/api/wishlist", json={"name": "Red dot", "kind": "optic"}).json()
    _off(http, "wishlist")
    assert http.get("/api/wishlist").status_code == 404
    assert "turned off" in http.get("/api/wishlist").json()["detail"]
    assert http.post("/api/wishlist", json={"name": "Nope"}).status_code == 404
    _on(http, "wishlist")
    assert [item["id"] for item in http.get("/api/wishlist").json()["items"]] == [wish["id"]]


# --- hidden data and gated endpoints, one feature at a time ---------------------

def test_wishlist_off_hides_count_and_routes_but_keeps_rows(client):
    http, _ = client
    http.post("/api/wishlist", json={"name": "Sling"})
    assert http.get("/api/dashboard").json()["wishlist_count"] == 1
    _off(http, "wishlist")
    assert http.get("/api/dashboard").json()["wishlist_count"] == 0
    assert http.get("/api/wishlist/1").status_code == 404
    assert http.post("/api/wishlist/1/got-it").status_code == 404
    _on(http, "wishlist")
    assert http.get("/api/dashboard").json()["wishlist_count"] == 1


def test_ammo_off_empties_the_list_and_every_ammo_stat(client):
    http, _ = client
    gun = _gun(http)
    line = http.post("/api/ammo", json={"caliber": ".380", "brand": "Fed", "load": "FMJ", "quantity": 20, "low_stock_threshold": 100}).json()
    home = http.get("/api/dashboard").json()
    assert home["ammo_lot_count"] == 1 and home["ammo_on_hand"] == 20 and any(i["type"] == "ammo" for i in home["needs_attention"])
    _off(http, "ammo")
    assert http.get("/api/ammo").json() == []
    assert http.get(f"/api/ammo/{line['id']}").status_code == 404
    assert http.post("/api/ammo", json={"caliber": "9mm"}).status_code == 404
    assert http.post(f"/api/ammo/{line['id']}/adjust", json={"delta": 5}).status_code == 404
    home = http.get("/api/dashboard").json()
    assert home["ammo_lot_count"] == 0 and home["ammo_on_hand"] == 0 and not any(i["type"] == "ammo" for i in home["needs_attention"])
    # Logging a range day still works, and an ammo link made earlier survives.
    day = http.post("/api/range-days", json={"shot_date": _ago(0), "guns": [{"firearm_id": gun["id"], "rounds": 5}]})
    assert day.status_code == 201
    _on(http, "ammo")
    assert http.get(f"/api/ammo/{line['id']}").json()["on_hand"] == 20
    assert http.get("/api/dashboard").json()["ammo_lot_count"] == 1


def test_batteries_off_hides_status_attention_and_endpoint_but_keeps_dates(client):
    http, _ = client
    acc = http.post("/api/accessories", json={"kind": "Red dot", "make": "Holosun", "model": "507C", "battery_type": "CR2032", "battery_changed_on": _ago(500)}).json()
    assert acc["battery"]["due"] is True
    assert any(i["type"] == "battery" for i in http.get("/api/dashboard").json()["needs_attention"])
    _off(http, "batteries")
    shown = http.get(f"/api/accessories/{acc['id']}").json()
    assert shown["battery"] is None
    assert shown["battery_type"] == "CR2032" and shown["battery_changed_on"] == _ago(500)  # stored, so the form keeps it
    home = http.get("/api/dashboard").json()
    assert home["batteries_due"] == 0 and not any(i["type"] == "battery" for i in home["needs_attention"])
    assert http.post(f"/api/accessories/{acc['id']}/battery-changed", json={}).status_code == 404
    # Saving the accessory with the hidden fields as they were changes nothing.
    http.patch(f"/api/accessories/{acc['id']}", json={"notes": "edited", "battery_type": "CR2032", "battery_changed_on": _ago(500)})
    _on(http, "batteries")
    back = http.get(f"/api/accessories/{acc['id']}").json()
    assert back["battery"]["due"] is True and back["notes"] == "edited"


def test_maintenance_off_stops_due_reminders_and_hides_parts_only(client):
    http, _ = client
    gun = _gun(http, cleaning_interval=10)
    http.post(f"/api/firearms/{gun['id']}/parts", json={"name": "Recoil spring", "interval_rounds": 5})
    http.post("/api/range-days", json={"shot_date": _ago(1), "guns": [{"firearm_id": gun["id"], "rounds": 40}]})
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["cleaning_due"] is True and detail["parts_due"] == ["Recoil spring"] and len(detail["parts"]) == 1
    _off(http, "maintenance")
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["cleaning_due"] is False and detail["parts_due"] == [] and detail["parts"] == []
    assert detail["cleaning_interval"] == 10  # the setting is kept
    assert detail["rounds_since_cleaning"] == 40  # counts and the cleaning log are plain records
    urgent = [badge for item in http.get("/api/dashboard").json()["needs_attention"] for badge in item["urgent"]]
    assert urgent == []
    assert http.post(f"/api/firearms/{gun['id']}/parts", json={"name": "x"}).status_code == 404
    assert http.patch("/api/parts/1", json={"name": "x"}).status_code == 404
    _on(http, "maintenance")
    assert http.get(f"/api/firearms/{gun['id']}").json()["parts_due"] == ["Recoil spring"]


def test_cleaning_guides_off_hides_links_and_suggestions(client):
    http, _ = client
    gun = _gun(http, make="Ruger", model="LCP")
    http.post(f"/api/firearms/{gun['id']}/guides", json={"title": "Manual", "url": "https://example.com/m.pdf"})
    assert len(http.get(f"/api/firearms/{gun['id']}").json()["guides"]) == 1
    _off(http, "cleaning_guides")
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["guides"] == [] and detail["suggestions"] == []
    assert http.get(f"/api/firearms/{gun['id']}/guides").status_code == 404
    assert http.post(f"/api/firearms/{gun['id']}/guides", json={"title": "x", "url": "https://example.com"}).status_code == 404
    _on(http, "cleaning_guides")
    assert len(http.get(f"/api/firearms/{gun['id']}").json()["guides"]) == 1


def test_weather_off_skips_the_lookup_and_autofill(client, monkeypatch):
    http, _ = client
    http.app.state.settings.weather_entity = "weather.home"
    calls = []
    from app import weather

    monkeypatch.setattr(weather, "current_weather", lambda entity: (calls.append(entity) or "72°F, Clear", "ok"))
    gun = _gun(http)
    assert http.get("/api/weather").json()["weather"] == "72°F, Clear"
    day = http.post("/api/range-days", json={"shot_date": _ago(0), "guns": [{"firearm_id": gun["id"], "rounds": 5}]}).json()
    assert day["weather"] == "72°F, Clear"
    calls.clear()
    _off(http, "weather")
    assert http.get("/api/weather").json() == {"configured": False, "weather": None, "status": "off"}
    day = http.post("/api/range-days", json={"shot_date": _ago(0), "guns": [{"firearm_id": gun["id"], "rounds": 5}]}).json()
    assert day["weather"] == "" and calls == []


def test_malfunction_logging_off_refuses_malfunction_taps_only(client):
    http, _ = client
    gun = _gun(http)
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"]}]}).json()["id"]
    assert http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "kind": "malfunction", "type": "fte"}).status_code in (200, 201)
    _off(http, "malfunctions")
    refused = http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "kind": "malfunction", "type": "fte"})
    assert refused.status_code == 404
    assert http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "kind": "rounds", "delta": 10}).status_code in (200, 201)
    _on(http, "malfunctions")
    assert http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "kind": "malfunction", "type": "fte"}).status_code in (200, 201)


def test_privacy_controls_off_unmasks_but_keeps_the_saved_choice(client):
    http, _ = client
    assert http.patch("/api/prefs", json={"privacy_mode": True}).json()["privacy_mode"] is True
    _off(http, "privacy")
    prefs = http.get("/api/prefs").json()
    assert prefs["privacy_mode"] is False and prefs["features"]["privacy"] is False
    assert http.patch("/api/prefs", json={"privacy_mode": False}).status_code == 404
    _on(http, "privacy")
    assert http.get("/api/prefs").json()["privacy_mode"] is True  # remembered
    # The PIN is not a feature switch.
    assert http.get("/api/pin/status").status_code == 200


# --- Recall watch: no fetching, no items, no sensor -----------------------------

def test_recall_watch_off_hides_hits_and_refuses_check_now(client):
    http, _ = client
    gun = _gun(http)
    conn = _conn(http)
    recalls.store_hits(conn, [{"firearm_id": gun["id"], "source_id": "r", "source_name": "Ruger", "url": "https://ruger.com/x", "title": "Notice", "snippet": "", "fingerprint": "f"}])
    conn.close()
    assert http.get("/api/dashboard").json()["recalls_new"] == 1
    _off(http, "recall_watch")
    home = http.get("/api/dashboard").json()
    assert home["recalls_new"] == 0 and not any(i["type"] == "recall" for i in home["needs_attention"])
    assert http.get("/api/recalls").status_code == 404
    assert http.post("/api/recalls/check").status_code == 404
    assert http.post("/api/recalls/1/dismiss").status_code == 404
    _on(http, "recall_watch")
    assert http.get("/api/dashboard").json()["recalls_new"] == 1


def test_daily_watcher_does_not_fetch_while_the_switch_is_off(monkeypatch):
    runs = []
    monkeypatch.setattr(recalls, "run_check", lambda *a, **k: runs.append(1))
    monkeypatch.setattr(recalls, "fetch_url", lambda *a, **k: pytest.fail("no page may be fetched while Recall watch is off"))
    state = {"on": False}
    watcher = recalls.DailyWatcher(
        lambda fn: fn(None), first_delay=0, interval=0.02, enabled=lambda: state["on"]
    )
    monkeypatch.setattr(watcher, "_due", lambda: True)
    watcher.start()
    time.sleep(0.25)
    assert runs == []  # off: the loop keeps waking but never checks
    state["on"] = True
    deadline = time.time() + 3
    while not runs and time.time() < deadline:
        time.sleep(0.02)
    watcher.stop()
    assert runs  # on again without a restart


def test_watcher_survives_a_broken_switch_read(monkeypatch):
    runs = []
    monkeypatch.setattr(recalls, "run_check", lambda *a, **k: runs.append(1))

    def broken():
        raise RuntimeError("db locked")

    watcher = recalls.DailyWatcher(lambda fn: fn(None), first_delay=0, interval=0.02, enabled=broken)
    monkeypatch.setattr(watcher, "_due", lambda: True)
    watcher.start()
    time.sleep(0.15)
    watcher.stop()
    assert runs == []


# --- MQTT: switched-off features publish nothing -------------------------------

def test_mqtt_drops_sensors_of_features_that_are_off_and_restores_them(client):
    http, _ = client
    gun = _gun(http)
    http.post("/api/ammo", json={"caliber": ".380", "brand": "Fed", "load": "FMJ", "quantity": 20})
    http.post("/api/accessories", json={"kind": "Red dot", "make": "Holosun", "battery_type": "CR2032", "battery_changed_on": _ago(500)})

    def topics():
        conn = _conn(http)
        try:
            return set(dict(build_messages(collect_snapshot(conn, date.today(), 90), "homeassistant")))
        finally:
            conn.close()

    def has(fragment, found):
        return any(fragment in topic for topic in found)

    everything = topics()
    for fragment in ("ra_batteries_due", "ra_possible_recalls", "ra_ammo_on_hand", "ra_range_nudge", "ra_ammo_1_quantity", f"ra_firearm_{gun['id']}_cleaning_due", f"ra_firearm_{gun['id']}_malfunctions"):
        assert has(fragment, everything), fragment
    _off(http, "batteries", "recall_watch", "ammo", "range_nudge", "maintenance", "malfunctions")
    reduced = topics()
    for fragment in ("ra_batteries_due", "ra_possible_recalls", "ra_ammo_on_hand", "ra_range_nudge", "ra_ammo_1", f"ra_firearm_{gun['id']}_cleaning_due", f"ra_firearm_{gun['id']}_malfunctions"):
        assert not has(fragment, reduced), fragment
    assert has("ra_gun_count", reduced) and has("ra_total_rounds", reduced) and has(f"ra_firearm_{gun['id']}_lifetime_rounds", reduced)
    _on(http, "batteries", "recall_watch", "ammo", "range_nudge", "maintenance", "malfunctions")
    assert topics() == everything


def test_changing_a_switch_republishes_mqtt(client):
    http, _ = client
    calls = []

    class Fake:
        def notify(self):
            calls.append(1)

    http.app.state.mqtt = Fake()
    _off(http, "ammo")
    assert calls == [1]
    http.app.state.mqtt = None


# --- export and restore --------------------------------------------------------

def test_switches_travel_in_a_backup_and_old_backups_restore_with_everything_on(client):
    http, _ = client
    _off(http, "ammo", "share_card", "privacy")
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    saved = {row["key"]: row["value"] for row in data["app_settings"] if row["key"].startswith("feature.")}
    assert saved == {"feature.ammo": "0", "feature.share_card": "0", "feature.privacy": "0"}
    _on(http, "ammo", "share_card", "privacy")
    assert all(_state(http).values())
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    state = _state(http)
    assert state["ammo"] is False and state["share_card"] is False and state["privacy"] is False and state["wishlist"] is True

    # A backup from before 1.8.0 has no feature rows at all, so everything comes back on.
    data["app_settings"] = [row for row in data["app_settings"] if not row["key"].startswith("feature.")]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")}).status_code == 200
    assert all(_state(http).values())
    # A zip that predates app_settings entirely also restores.
    data.pop("app_settings")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("older.zip", buf.getvalue(), "application/zip")}).status_code == 200
    assert all(_state(http).values())


def test_turning_features_off_deletes_nothing(client):
    http, _ = client
    gun = _gun(http)
    http.post("/api/wishlist", json={"name": "Sling"})
    http.post("/api/ammo", json={"caliber": ".380", "quantity": 5})
    http.post("/api/accessories", json={"kind": "Red dot", "battery_type": "AA", "battery_changed_on": _ago(10)})
    http.post(f"/api/firearms/{gun['id']}/parts", json={"name": "Spring"})
    http.post(f"/api/firearms/{gun['id']}/guides", json={"title": "Manual", "url": "https://example.com/m"})
    before = json.loads(zipfile.ZipFile(io.BytesIO(http.get("/api/export").content)).read("data.json"))
    _off(http, *features.IDS)
    after = json.loads(zipfile.ZipFile(io.BytesIO(http.get("/api/export").content)).read("data.json"))
    after["app_settings"] = [row for row in after["app_settings"] if not row["key"].startswith("feature.")]
    for table, rows in before.items():
        if table != "app_settings":
            assert after[table] == rows, table
    assert not any(row["key"].startswith("feature.") for row in before["app_settings"])


# --- the page and the markers --------------------------------------------------

def test_ui_has_a_class_and_a_rule_for_every_feature():
    js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    declared = re.search(r"const FEATURE_IDS = \[(.*?)\];", js, re.S).group(1)
    assert re.findall(r'"([a-z_]+)"', declared) == list(features.IDS)
    for key in features.IDS:
        assert f"body.off-{key} .f-{key}" in css, key
    for key in ("wishlist", "ammo", "batteries", "trackers", "maintenance", "malfunctions", "weather", "share_card", "privacy"):
        assert f"f-{key}" in js, key
    assert "#/more/features" in js and "async function renderFeatures" in js
    guarded = re.search(r"const ROUTE_FEATURES = \{(.*?)\};", js, re.S).group(1)
    for page in ("wishlist", "wish-form", "ammo", "ammo-detail", "ammo-form", "recalls", "share"):
        assert page in guarded, page


def test_attention_and_more_pages_respect_the_switches_in_the_ui_code():
    js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "ROUTE_FEATURES" in js and "renderFeatureOff" in js
    assert 'if (!feat("trackers")' in js and 'if (!feat("cleaning_guides")) return ""' in js and 'if (!feat("batteries")) return ""' in js


def test_each_toggle_name_is_unique_and_reads_naturally():
    names = [item[1] for item in features.FEATURES]
    assert len(set(names)) == len(names)
    assert all(len(item[2]) <= 100 for item in features.FEATURES)
