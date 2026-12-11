import io
import json
import zipfile
from datetime import date, timedelta

from app.batteries import add_months
from app.db import MIGRATIONS, connect, migrate
from app.mqtt_pub import build_messages, collect_snapshot


def _acc(http, **extra):
    payload = {"kind": "Red dot", "make": "Holosun", "model": "507C", "battery_type": "CR2032"}
    payload.update(extra)
    response = http.post("/api/accessories", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def test_v8_database_upgrades_to_v9_with_backup_and_keeps_rows(tmp_path):
    backups = tmp_path / "backups"
    conn = connect(tmp_path / "t.db")
    migrate(conn, backups, migrations=[step for step in MIGRATIONS if step.version <= 8])
    conn.execute("INSERT INTO locations (name, sort_order, created_at, kind) VALUES ('Safe', 0, 'now', 'safe')")
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('Glock', '19', 'now', 'now')")
    conn.execute("INSERT INTO accessories (kind, make, created_at, updated_at) VALUES ('Light', 'Streamlight', 'now', 'now')")
    conn.commit()
    assert MIGRATIONS[-1].version >= 9
    assert migrate(conn, backups) == MIGRATIONS[-1].version
    assert list(backups.glob("pre-migrate-v8-*.db"))
    row = conn.execute("SELECT battery_type, battery_changed_on, battery_interval_months FROM accessories").fetchone()
    assert tuple(row) == ("", None, None)
    assert tuple(conn.execute("SELECT tracker_name, tracker_type FROM locations").fetchone()) == ("", "")
    assert conn.execute("SELECT COUNT(*) FROM battery_changes").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM recall_hits").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM firearms").fetchone()[0] == 1
    # Running it again changes nothing.
    from app.db import _apply_v9

    _apply_v9(conn)
    conn.close()


def test_lock_box_kind_with_parent_and_validation(client):
    http, _ = client
    truck = http.post("/api/locations", json={"name": "Truck", "kind": "vehicle"}).json()
    box = http.post("/api/locations", json={"name": "Console vault", "kind": "lockbox", "parent_location_id": truck["id"]}).json()
    assert box["kind"] == "lockbox" and box["parent_name"] == "Truck"
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "43X", "location_id": box["id"]}).json()
    assert http.get(f"/api/firearms/{gun['id']}").json()["location_kind"] == "lockbox"
    assert http.post("/api/locations", json={"name": "Nope", "kind": "lock box"}).status_code == 400


def test_battery_defaults_due_logic_and_quick_change(client):
    http, _ = client
    fresh = _acc(http, battery_changed_on=_ago(30))
    assert fresh["battery_interval_months"] == 12  # defaulted
    assert fresh["battery"]["state"] == "ok" and not fresh["battery"]["due"]
    assert fresh["battery_history"][0]["notes"] == "Starting point"
    old = _acc(http, make="Streamlight", model="TLR-1", kind="Light", battery_type="cr123a", battery_changed_on=_ago(400))
    assert old["battery_type"] == "CR123A" and old["battery"]["due"] and "Overdue" in old["battery"]["text"]
    unknown = _acc(http, make="Aimpoint", model="T2", battery_type="AAA")
    assert unknown["battery"]["state"] == "unknown" and not unknown["battery"]["due"]
    none = _acc(http, kind="Sling", make="Blue Force", model="Vickers", battery_type="")
    assert none["battery"] is None and none["battery_interval_months"] is None

    home = http.get("/api/dashboard").json()
    battery_items = [item for item in home["needs_attention"] if item["type"] == "battery"]
    assert [item["id"] for item in battery_items] == [old["id"]]
    assert battery_items[0]["title"] == "Streamlight battery due"
    assert home["batteries_due"] == 1

    changed = http.post(f"/api/accessories/{old['id']}/battery-changed", json={}).json()
    assert changed["battery_changed_on"] == date.today().isoformat() and not changed["battery"]["due"]
    assert len(changed["battery_history"]) == 2
    assert http.get("/api/dashboard").json()["batteries_due"] == 0
    assert http.post(f"/api/accessories/{none['id']}/battery-changed", json={}).status_code == 400
    assert http.post(f"/api/accessories/{old['id']}/battery-changed", json={"changed_on": "nope"}).status_code == 400

    # Deleting a mis-tap restores the earlier date.
    newest = changed["battery_history"][0]["id"]
    undone = http.delete(f"/api/battery-changes/{newest}").json()
    assert undone["battery_changed_on"] == _ago(400) and undone["battery"]["due"]

    # Edits: bad type rejected; clearing the type clears the rest.
    assert http.patch(f"/api/accessories/{old['id']}", json={"battery_type": "D cell"}).status_code == 400
    assert http.patch(f"/api/accessories/{old['id']}", json={"battery_interval_months": 0}).status_code == 400
    custom = http.patch(f"/api/accessories/{old['id']}", json={"battery_interval_months": 24}).json()
    assert custom["battery_interval_months"] == 24 and not custom["battery"]["due"]
    cleared = http.patch(f"/api/accessories/{old['id']}", json={"battery_type": ""}).json()
    assert cleared["battery"] is None and cleared["battery_changed_on"] is None


def test_battery_shows_on_the_gun_page_and_month_math():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2025, 12, 15), 12) == date(2026, 12, 15)


def test_gun_page_lists_attached_accessory_battery(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19"}).json()
    _acc(http, firearm_id=gun["id"], battery_changed_on=_ago(800))
    page = http.get(f"/api/firearms/{gun['id']}").json()
    assert page["accessories"][0]["battery"]["due"] is True
    item = [i for i in http.get("/api/dashboard").json()["needs_attention"] if i["type"] == "battery"][0]
    assert "Glock 19" in item["subtitle"]


def test_trackers_on_locations_firearms_and_wishes(client):
    http, _ = client
    bag = http.post("/api/locations", json={"name": "Range bag", "kind": "bag", "tracker_name": "Range bag", "tracker_type": "airtag"}).json()
    assert bag["tracker_name"] == "Range bag" and bag["tracker_type"] == "airtag"
    assert http.patch(f"/api/locations/{bag['id']}", json={"name": "Bag 2"}).json()["tracker_name"] == "Range bag"  # untouched
    tag = http.patch(f"/api/locations/{bag['id']}", json={"tracker_name": "Tile on bag", "tracker_type": "tile"}).json()
    assert tag["tracker_type"] == "tile"
    defaulted = http.patch(f"/api/locations/{bag['id']}", json={"tracker_name": "Tag"}).json()
    assert defaulted["tracker_type"] == "airtag"
    assert http.patch(f"/api/locations/{bag['id']}", json={"tracker_type": "gps"}).status_code == 400
    assert http.patch(f"/api/locations/{bag['id']}", json={"tracker_name": ""}).json()["tracker_type"] == ""
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19", "tracker_name": "Case tag", "tracker_type": "other"}).json()
    assert gun["tracker_name"] == "Case tag" and http.get("/api/firearms").json()[0]["tracker_name"] == "Case tag"
    wish = http.post("/api/wishlist", json={"name": "Case", "kind": "gun", "make": "Staccato", "model": "P", "tracker_name": "Wish tag"}).json()
    assert wish["tracker_name"] == "Wish tag" and wish["tracker_type"] == "airtag"
    got = http.post(f"/api/wishlist/{wish['id']}/got-it").json()
    created = http.get(f"/api/firearms/{got['created']['id']}").json()
    assert created["tracker_name"] == "Wish tag"


def test_export_restore_new_data_and_old_zip(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Ruger", "model": "LCP", "tracker_name": "Tag", "tracker_type": "tile"}).json()
    box = http.post("/api/locations", json={"name": "Nightstand vault", "kind": "lockbox", "tracker_name": "Vault tag"}).json()
    acc = _acc(http, battery_changed_on=_ago(500))
    http.post(f"/api/accessories/{acc['id']}/battery-changed", json={"notes": "swap"})
    from app import recalls

    with_db_conn = connect(_db_path(http))
    recalls.store_hits(
        with_db_conn,
        [{"firearm_id": gun["id"], "source_id": "ruger", "source_name": "Ruger", "url": "https://ruger.com/x", "title": "LCP notice", "snippet": "s", "fingerprint": "abc"}],
    )
    with_db_conn.close()
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert len(data["battery_changes"]) == 2 and len(data["recall_hits"]) == 1
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    restored = http.get(f"/api/accessories/{acc['id']}").json()
    assert len(restored["battery_history"]) == 2 and restored["battery_type"] == "CR2032"
    assert http.get(f"/api/firearms/{gun['id']}").json()["tracker_name"] == "Tag"
    assert [loc["tracker_name"] for loc in http.get("/api/locations").json()] == ["Vault tag"]
    assert http.get("/api/recalls").json()["hits"][0]["title"] == "LCP notice"

    # An older zip without any of the new tables or columns restores with defaults.
    for key in ("battery_changes", "recall_hits"):
        data.pop(key)
    for table, columns in (
        ("accessories", ("battery_type", "battery_changed_on", "battery_interval_months")),
        ("firearms", ("tracker_name", "tracker_type")),
        ("locations", ("tracker_name", "tracker_type")),
    ):
        data[table] = [{k: v for k, v in row.items() if k not in columns} for row in data[table]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")}).status_code == 200
    old = http.get(f"/api/accessories/{acc['id']}").json()
    assert old["battery"] is None and old["battery_history"] == []
    assert http.get("/api/recalls").json()["hits"] == []
    assert http.get(f"/api/firearms/{gun['id']}").json()["tracker_name"] == ""


def test_import_rejects_bad_new_values(client):
    http, _ = client
    http.post("/api/firearms", json={"make": "Ruger", "model": "LCP"})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))

    def attempt(mutate):
        copy = json.loads(json.dumps(data))
        mutate(copy)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
            archive.writestr("data.json", json.dumps(copy))
        return http.post("/api/import", files={"file": ("x.zip", buf.getvalue(), "application/zip")}).status_code

    assert attempt(lambda d: d["firearms"][0].update(tracker_type="gps")) == 400
    assert attempt(lambda d: d["recall_hits"].append({"id": 1, "firearm_id": 1, "source_id": "s", "source_name": "s", "url": "javascript:alert(1)", "title": "t", "snippet": "", "fingerprint": "f", "first_seen": "x", "status": "new", "notified": 0, "updated_at": "x"})) == 400
    assert attempt(lambda d: d["battery_changes"].append({"id": 1, "accessory_id": 99, "changed_on": "2026-01-01", "battery_type": "AA", "notes": "", "created_at": "x"})) == 400


def test_mqtt_has_only_counts_for_batteries_and_recalls(tmp_path):
    conn = connect(tmp_path / "t.db")
    migrate(conn, tmp_path / "backups")
    from app import recalls
    from app.repository import create_accessory, create_firearm

    gun = create_firearm(conn, {"make": "Ruger", "model": "LCP", "serial": "SN-CANARY-12345"}, "2026-01-01")
    create_accessory(conn, {"kind": "Red dot", "make": "Holosun", "model": "SECRET-OPTIC", "battery_type": "CR2032", "battery_changed_on": "2020-01-01"}, "2026-01-01")
    recalls.store_hits(conn, [{"firearm_id": gun["id"], "source_id": "r", "source_name": "Ruger", "url": "https://ruger.com/x", "title": "SECRET-RECALL-TITLE", "snippet": "", "fingerprint": "f"}])
    snapshot = collect_snapshot(conn, date.today(), 90)
    assert snapshot["collection"]["batteries_due"] == 1 and snapshot["collection"]["recalls_new"] == 1
    messages = dict(build_messages(snapshot, "homeassistant"))
    assert messages["range_assistant/collection/batteries_due"] == "1"
    assert messages["range_assistant/collection/possible_recalls"] == "1"
    blob = "\n".join(f"{topic} {payload}" for topic, payload in messages.items())
    for secret in ("SECRET-OPTIC", "SECRET-RECALL-TITLE", "SN-CANARY-12345", "Holosun"):
        assert secret not in blob
    conn.close()


def _db_path(http):
    return http.app.state.settings.db_path
