import io
import json
import zipfile

from app.db import MIGRATIONS, connect, migrate


def test_location_kind_parent_and_cycle_guard(client):
    http, _ = client
    truck = http.post("/api/locations", json={"name": "Truck", "kind": "vehicle"}).json()
    bag = http.post("/api/locations", json={"name": "Range bag", "kind": "bag", "parent_location_id": truck["id"]}).json()
    assert bag["kind"] == "bag" and bag["parent_name"] == "Truck"
    plain = http.post("/api/locations", json={"name": "Somewhere"}).json()
    assert plain["kind"] == "other"
    assert http.post("/api/locations", json={"name": "X", "kind": "spaceship"}).status_code == 400
    assert http.patch(f"/api/locations/{truck['id']}", json={"parent_location_id": bag["id"]}).status_code == 400
    assert http.patch(f"/api/locations/{bag['id']}", json={"parent_location_id": bag["id"]}).status_code == 400
    renamed = http.patch(f"/api/locations/{bag['id']}", json={"name": "Pistol bag"}).json()
    assert renamed["kind"] == "bag" and renamed["parent_location_id"] == truck["id"]
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19", "location_id": bag["id"]}).json()
    assert http.get(f"/api/firearms/{gun['id']}").json()["location_kind"] == "bag"
    assert http.get("/api/firearms").json()[0]["location_kind"] == "bag"


def test_locations_export_restore_with_parent_and_old_zip(client):
    http, _ = client
    bag = http.post("/api/locations", json={"name": "Bag", "kind": "bag"}).json()
    safe = http.post("/api/locations", json={"name": "Safe", "kind": "safe"}).json()
    http.patch(f"/api/locations/{bag['id']}", json={"parent_location_id": safe["id"]})  # parent has the higher id
    blob = http.get("/api/export").content
    restored = http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")})
    assert restored.status_code == 200, restored.text
    by_name = {loc["name"]: loc for loc in http.get("/api/locations").json()}
    assert by_name["Bag"]["parent_location_id"] == safe["id"] and by_name["Safe"]["kind"] == "safe"

    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    data["locations"] = [{k: v for k, v in row.items() if k not in ("kind", "parent_location_id")} for row in data["locations"]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")}).status_code == 200
    assert {loc["kind"] for loc in http.get("/api/locations").json()} == {"other"}


def test_existing_locations_migrate_to_other(tmp_path):
    conn = connect(tmp_path / "t.db")
    migrate(conn, tmp_path / "backups", migrations=[step for step in MIGRATIONS if step.version <= 4])
    conn.execute("INSERT INTO locations (name, sort_order, created_at) VALUES ('Old safe', 0, 'now')")
    conn.commit()
    migrate(conn, tmp_path / "backups")
    assert tuple(conn.execute("SELECT name, kind, parent_location_id FROM locations").fetchone()) == ("Old safe", "other", None)
    conn.close()
