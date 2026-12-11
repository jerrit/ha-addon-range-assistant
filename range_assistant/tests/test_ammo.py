import io
import json
import sqlite3
import zipfile

from PIL import Image

from app.db import Migration, connect, migrate
from app.mqtt_pub import build_messages, collect_snapshot


def _gun(http, **extra):
    payload = {"make": "Glock", "model": "19", "caliber": "9mm", "serial": "SN-1"}
    payload.update(extra)
    response = http.post("/api/firearms", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_range_days_deduct_ammo_and_put_it_back(client):
    http, _ = client
    gun = _gun(http)
    ammo = http.post(
        "/api/ammo",
        json={"caliber": "9mm", "brand": "Federal", "load": "115gr FMJ", "quantity": 500, "low_stock_threshold": 200, "cost_per_round": "0.28"},
    )
    assert ammo.status_code == 201, ammo.text
    ammo = ammo.json()
    assert ammo["on_hand"] == 500
    assert ammo["value"] == 140.0

    day = http.post(
        "/api/range-days",
        json={"shot_date": "2026-12-01", "guns": [{"firearm_id": gun["id"], "rounds": 100, "ammo_id": ammo["id"]}]},
    ).json()
    assert day["guns"][0]["ammo_id"] == ammo["id"]
    assert "Federal" in day["guns"][0]["ammo_label"]
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 400

    # The detail-page steppers send rounds only; the ammo link must survive.
    day = http.patch(f"/api/range-days/{day['id']}", json={"guns": [{"firearm_id": gun["id"], "rounds": 350}]}).json()
    assert day["guns"][0]["ammo_id"] == ammo["id"]
    detail = http.get(f"/api/ammo/{ammo['id']}").json()
    assert detail["on_hand"] == 150
    assert detail["low_stock"] is True
    assert detail["range_days"][0]["rounds"] == 350

    home = http.get("/api/dashboard").json()
    assert any(item["type"] == "ammo" and item["id"] == ammo["id"] for item in home["needs_attention"])

    http.patch(f"/api/range-days/{day['id']}", json={"guns": [{"firearm_id": gun["id"], "rounds": 350, "ammo_id": None}]})
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 500

    http.patch(f"/api/range-days/{day['id']}", json={"guns": [{"firearm_id": gun["id"], "rounds": 50, "ammo_id": ammo["id"]}]})
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 450
    blocked = http.delete(f"/api/ammo/{ammo['id']}")
    assert blocked.status_code == 409
    assert http.delete(f"/api/range-days/{day['id']}").status_code == 204
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 500

    counted = http.post(f"/api/ammo/{ammo['id']}/adjust", json={"count": 480}).json()
    assert counted["on_hand"] == 480
    assert counted["adjustments"][0]["delta"] == -20
    assert counted["adjustments"][0]["reason"] == "count"
    bought = http.post(f"/api/ammo/{ammo['id']}/adjust", json={"delta": 1000}).json()
    assert bought["on_hand"] == 1480
    assert bought["adjustments"][0]["reason"] == "purchase"
    assert http.delete(f"/api/ammo/{ammo['id']}").status_code == 204


def test_needs_attention_lists_missing_details_and_due_items(client):
    http, _ = client
    bare = _gun(http, serial="", make="Ruger", model="10/22")
    due = _gun(http, serial="SN-2", current_value=400, cleaning_interval=100)
    http.post("/api/range-days", json={"shot_date": "2026-12-01", "guns": [{"firearm_id": due["id"], "rounds": 150}]})
    http.post(
        "/api/licenses",
        json={"doc_type": "LTC", "issuing_state": "TX", "expiration_date": "2000-01-01"},
    )
    items = http.get("/api/dashboard").json()["needs_attention"]
    by_id = {(item["type"], item["id"]): item for item in items}
    assert set(by_id[("firearm", bare["id"])]["missing"]) == {"No serial", "No photo", "No value", "No receipt"}
    assert by_id[("firearm", due["id"])]["urgent"] == ["Cleaning due"]
    assert "No value" not in by_id[("firearm", due["id"])]["missing"]
    assert items[0]["urgent"]  # urgent items sort first
    assert any(item["type"] == "license" and item["urgent"] == ["Expired"] for item in items)


def test_ammo_mqtt_has_no_cost_or_location(tmp_path):
    conn = connect(tmp_path / "t.db")
    migrate(conn, tmp_path / "b")
    from app.repository import create_ammo, create_location

    place = create_location(conn, {"name": "LOC-CANARY-AMMO"})
    create_ammo(
        conn,
        {"caliber": "9mm", "brand": "Federal", "quantity": 50, "low_stock_threshold": 100, "cost_per_round": "0.31", "notes": "NOTE-CANARY", "location_id": place["id"]},
    )
    from datetime import date

    snapshot = collect_snapshot(conn, date(2026, 12, 1), 90)
    blob = json.dumps(build_messages(snapshot))
    assert "ra_ammo_1_quantity" in blob and "ra_ammo_1_low_stock" in blob
    ammo_blob = json.dumps([item for item in build_messages(snapshot) if "ra_ammo" in item[0] + item[1] or "/ammo/" in item[0]])
    assert "LOC-CANARY-AMMO" not in ammo_blob
    assert "NOTE-CANARY" not in blob
    assert "0.31" not in blob
    messages = dict(build_messages(snapshot))
    assert messages["range_assistant/ammo/1/quantity"] == "50"
    assert messages["range_assistant/ammo/1/low_stock"] == "on"
    conn.close()


def test_export_round_trip_keeps_ammo_and_old_zip_still_restores(client):
    http, data = client
    gun = _gun(http)
    ammo = http.post("/api/ammo", json={"caliber": "9mm", "brand": "CCI", "quantity": 300}).json()
    http.post(f"/api/ammo/{ammo['id']}/adjust", json={"delta": -10, "notes": "gave away"})
    http.post("/api/range-days", json={"shot_date": "2026-12-01", "guns": [{"firearm_id": gun["id"], "rounds": 40, "ammo_id": ammo["id"]}]})
    exported = http.get("/api/export").content
    payload = json.loads(zipfile.ZipFile(io.BytesIO(exported)).read("data.json"))
    assert len(payload["ammo"]) == 1 and len(payload["ammo_adjustments"]) == 2
    assert payload["range_day_firearms"][0]["ammo_id"] == ammo["id"]

    http.delete(f"/api/firearms/{gun['id']}")
    restored = http.post("/api/import", files={"file": ("b.zip", exported, "application/zip")})
    assert restored.status_code == 200, restored.text
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 250

    # A 1.0.x zip: no ammo tables and no ammo_id column.
    old = dict(payload)
    old.pop("ammo")
    old.pop("ammo_adjustments")
    old["range_day_firearms"] = [{k: v for k, v in row.items() if k != "ammo_id"} for row in payload["range_day_firearms"]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(old))
    restored = http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")})
    assert restored.status_code == 200, restored.text
    assert http.get("/api/ammo").json() == []
    days = http.get("/api/range-days").json()
    assert days[0]["total_rounds"] == 40
    assert http.get(f"/api/range-days/{days[0]['id']}").json()["guns"][0]["ammo_id"] is None


def test_v2_database_upgrades_with_backup_and_keeps_rows(tmp_path):
    from app.db import MIGRATIONS

    database = tmp_path / "t.db"
    backups = tmp_path / "backups"
    conn = connect(database)
    migrate(conn, backups, migrations=[step for step in MIGRATIONS if step.version <= 2])
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('Glock', '19', 'x', 'x')")
    conn.execute(
        "INSERT INTO range_days (shot_date, shot_at, time_explicit, location, weather, notes, created_at, updated_at) VALUES ('2024-01-01', '2024-01-01T00:00:00', 0, '', '', '', 'x', 'x')"
    )
    conn.execute("INSERT INTO range_day_firearms (range_day_id, firearm_id, rounds) VALUES (1, 1, 75)")
    assert migrate(conn, backups) == max(step.version for step in MIGRATIONS)
    assert list(backups.glob("pre-migrate-v2-*.db"))
    row = conn.execute("SELECT rounds, ammo_id FROM range_day_firearms").fetchone()
    assert row["rounds"] == 75 and row["ammo_id"] is None
    conn.close()


def _jpeg_with_gps() -> bytes:
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "CAMERA-CANARY"
    exif[0x8825] = {1: "N", 2: (32.0, 47.0, 0.0), 3: "W", 4: (96.0, 48.0, 0.0)}
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 10, 10)).save(buf, "JPEG", exif=exif.tobytes())
    return buf.getvalue()


def test_uploads_lose_location_but_keep_orientation(client):
    http, data = client
    gun = _gun(http)
    raw = _jpeg_with_gps()
    photo = http.post(
        f"/api/firearms/{gun['id']}/photos",
        files={"file": ("gps.jpg", raw, "image/jpeg")},
        data={"kind": "gallery"},
    ).json()
    stored = (data / "files" / photo["filename"]).read_bytes()
    assert b"CAMERA-CANARY" not in stored
    exif = Image.open(io.BytesIO(stored)).getexif()
    assert 0x8825 not in exif
    assert exif.get(0x0112) == 6
    assert Image.open(io.BytesIO(stored)).tobytes() == Image.open(io.BytesIO(raw)).tobytes()


def test_strip_existing_photos_backs_up_originals_first(client):
    http, data = client
    gun = _gun(http)
    png = io.BytesIO()
    Image.new("RGB", (8, 8)).save(png, "PNG")
    photo = http.post(
        f"/api/firearms/{gun['id']}/photos",
        files={"file": ("a.png", png.getvalue(), "image/png")},
        data={"kind": "gallery"},
    ).json()
    # Simulate a photo saved by 1.0.x, before metadata was removed on upload.
    raw = _jpeg_with_gps()
    target = data / "files" / photo["filename"]
    old_name = target.name
    target.write_bytes(raw)
    conn = sqlite3.connect(data / "range_assistant.db")
    conn.execute("UPDATE photos SET content_type = 'image/jpeg' WHERE id = ?", (photo["id"],))
    conn.commit()
    conn.close()

    status = http.get("/api/photo-cleanup").json()
    assert status["photos_with_metadata"] == 1
    assert status["photos_with_location"] == 1
    assert http.post("/api/photo-cleanup", json={}).status_code == 400
    assert target.read_bytes() == raw

    result = http.post("/api/photo-cleanup", json={"confirm": True}).json()
    assert result["changed"] == 1
    folder = data / result["backup_folder"]
    assert (folder / old_name).read_bytes() == raw
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["files"][0]["file"] == old_name
    assert 0x8825 not in Image.open(target).getexif()
    assert http.get("/api/photo-cleanup").json()["photos_with_metadata"] == 0
    assert http.post("/api/photo-cleanup", json={"confirm": True}).json()["changed"] == 0
