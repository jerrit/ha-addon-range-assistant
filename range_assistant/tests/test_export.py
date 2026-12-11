import io
import json
import zipfile

from PIL import Image

from app.photos import store_upload
from app.repository import add_owner_photo, add_serial, create_firearm, create_location


def png_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (12, 40, 90)).save(buffer, "PNG")
    return buffer.getvalue()


def test_export_import_round_trip(client):
    http, data = client
    location = http.post("/api/locations", json={"name": "Main safe"}).json()
    gun = http.post(
        "/api/firearms",
        json={
            "make": "Glock",
            "model": "19",
            "serial": "SN-CANARY-99881",
            "caliber": "9mm",
            "firearm_type": "Pistol",
            "location_id": location["id"],
            "purchase_price": "19.99",
            "current_value": 500,
            "purchased_from": "Local shop",
            "cleaning_interval": 500,
            "notes": "Night sights",
        },
    )
    assert gun.status_code == 201, gun.text
    gun = gun.json()
    assert gun["serial"] == "SN-CANARY-99881"
    assert gun["purchase_price"] == 19.99
    extra = http.post(
        f"/api/firearms/{gun['id']}/serials",
        json={"label": "Slide", "serial": "SLIDE-CANARY-77661"},
    ).json()
    image = png_bytes()
    photo = http.post(
        f"/api/firearms/{gun['id']}/photos",
        files={"file": ("stamp.png", image, "image/png")},
        data={"kind": "serial", "caption": "stamped"},
    )
    assert photo.status_code == 201, photo.text
    http.post(
        "/api/range-days",
        json={"shot_date": "2024-03-02", "location": "Oak Range", "guns": [{"firearm_id": gun["id"], "rounds": 50}]},
    )
    http.post(f"/api/firearms/{gun['id']}/cleanings", json={"cleaned_at": "2024-03-02", "notes": "field strip"})
    license_row = http.post(
        "/api/licenses",
        json={
            "doc_type": "CCW",
            "issuing_state": "TX",
            "license_number": "LIC-CANARY-55443",
            "holder_name": "Jerrit",
            "expiration_date": "2027-01-01",
            "firearm_id": gun["id"],
        },
    ).json()
    front = http.post(
        f"/api/licenses/{license_row['id']}/photos",
        files={"file": ("front.png", image, "image/png")},
        data={"kind": "front"},
    )
    assert front.status_code == 201, front.text

    exported = http.get("/api/export")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/zip")
    archive = zipfile.ZipFile(io.BytesIO(exported.content))
    manifest = json.loads(archive.read("manifest.json"))
    payload = json.loads(archive.read("data.json"))
    assert manifest["format"] == 1
    assert payload["firearms"][0]["serial"] == "SN-CANARY-99881"
    assert payload["firearm_serials"][0]["serial"] == "SLIDE-CANARY-77661"
    assert payload["licenses"][0]["license_number"] == "LIC-CANARY-55443"
    assert extra["serial"] == "SLIDE-CANARY-77661"
    stored_name = payload["photos"][0]["filename"]
    assert archive.read("files/" + stored_name) == image

    other = http.post("/api/firearms", json={"make": "Temp", "model": "Gun", "serial": "SHOULD-VANISH"})
    assert other.status_code == 201

    restored = http.post("/api/import", files={"file": ("backup.zip", exported.content, "application/zip")})
    assert restored.status_code == 200, restored.text
    assert restored.json()["firearms"] == 1
    guns = http.get("/api/firearms").json()
    assert len(guns) == 1
    assert guns[0]["serial"] == "SN-CANARY-99881"
    assert guns[0]["location_name"] == "Main safe"
    detail = http.get(f"/api/firearms/{guns[0]['id']}").json()
    assert detail["serials"][0]["serial"] == "SLIDE-CANARY-77661"
    assert detail["photos"]["serial"]["caption"] == "stamped"
    photo_url = detail["photos"]["serial"]["url"]
    photo_bytes = http.get(photo_url if photo_url.startswith("/") else "/" + photo_url).content
    assert photo_bytes == image
    licenses = http.get("/api/licenses").json()
    assert licenses[0]["license_number"] == "LIC-CANARY-55443"
    assert licenses[0]["firearm_id"] == guns[0]["id"]
    assert list((data / "backups").glob("pre-import-*.db"))

    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps({"firearms": []}))
    rejected = http.post("/api/import", files={"file": ("bad.zip", bad.getvalue(), "application/zip")})
    assert rejected.status_code == 400
    assert http.get("/api/firearms").json()[0]["serial"] == "SN-CANARY-99881"

    slip = io.BytesIO()
    with zipfile.ZipFile(slip, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("files/../../etc/passwd", "nope")
        archive.writestr("data.json", "{}")
    rejected = http.post("/api/import", files={"file": ("slip.zip", slip.getvalue(), "application/zip")})
    assert rejected.status_code == 400
    assert http.get("/api/firearms").json()[0]["serial"] == "SN-CANARY-99881"


def test_direct_photo_helpers_keep_original_bytes(tmp_path):
    from app.settings import Settings

    data = tmp_path / "data"
    settings = Settings(
        data_dir=data,
        db_path=data / "range_assistant.db",
        files_dir=data / "files",
        thumbs_dir=data / "thumbs",
        backup_dir=data / "backups",
        mqtt_enabled=False,
        mqtt_host="",
        mqtt_port=1883,
        mqtt_username="",
        mqtt_password="",
        mqtt_discovery_prefix="homeassistant",
        expiration_warning_days=90,
    )
    settings.ensure_dirs()
    from app.db import connect, migrate

    connection = connect(settings.db_path)
    migrate(connection, settings.backup_dir)
    place = create_location(connection, {"name": "Main safe"})
    gun = create_firearm(
        connection,
        {"make": "Glock", "model": "19", "serial": "SN-1", "location_id": place["id"]},
        "2024-01-01",
    )
    add_serial(connection, gun["id"], {"label": "Barrel", "serial": "B-1"})
    raw = png_bytes()
    stored = store_upload(settings, raw, "gallery", "image/png", "gun.png")
    add_owner_photo(connection, "firearm", gun["id"], "gallery", "", stored)
    assert (settings.files_dir / stored["filename"]).read_bytes() == raw
    connection.close()
