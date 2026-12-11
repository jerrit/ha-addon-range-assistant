import io
import json
import zipfile

from PIL import Image


def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (90, 90, 90)).save(buf, "JPEG")
    return buf.getvalue()


def test_inline_notes_and_dated_log(client):
    http, data_dir = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19", "serial": "SN-N-1"}).json()
    patched = http.patch(f"/api/firearms/{gun['id']}", json={"notes": "Night sights, trigger job"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["notes"] == "Night sights, trigger job"
    assert patched.json()["make"] == "Glock"

    first = http.post(f"/api/firearms/{gun['id']}/notes", json={"noted_on": "2026-11-01", "body": "New recoil spring"}).json()
    second = http.post(f"/api/firearms/{gun['id']}/notes", json={"body": "Groups opened up at 15 yd"}).json()
    assert http.post(f"/api/firearms/{gun['id']}/notes", json={"body": "  "}).status_code == 400
    log = http.get(f"/api/firearms/{gun['id']}").json()["note_log"]
    assert [item["id"] for item in log] == [second["id"], first["id"]]  # newest first

    edited = http.patch(f"/api/notes/{first['id']}", json={"body": "New 17 lb recoil spring"}).json()
    assert edited["body"] == "New 17 lb recoil spring" and edited["noted_on"] == "2026-11-01"
    photo = http.post(f"/api/notes/{first['id']}/photos", files={"file": ("p.jpg", _jpeg(), "image/jpeg")})
    assert photo.status_code == 201, photo.text
    stored = data_dir / "files" / photo.json()["filename"]
    assert stored.exists()

    # Search text includes both the gun notes and the log.
    listed = http.get("/api/firearms").json()[0]
    assert "trigger job" in listed["notes_text"] and "recoil spring" in listed["notes_text"]

    assert http.delete(f"/api/notes/{first['id']}").status_code == 204
    assert not stored.exists()
    assert len(http.get(f"/api/firearms/{gun['id']}").json()["note_log"]) == 1


def test_notes_export_restore_and_not_in_mqtt(client):
    http, data_dir = client
    gun = http.post("/api/firearms", json={"make": "Sig", "model": "P365", "serial": "SN-N-2"}).json()
    note = http.post(f"/api/firearms/{gun['id']}/notes", json={"body": "secret-note-text"}).json()
    http.post(f"/api/notes/{note['id']}/photos", files={"file": ("p.jpg", _jpeg(), "image/jpeg")})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert data["firearm_notes"][0]["body"] == "secret-note-text"
    assert any(row["owner_type"] == "note" for row in data["photos"])
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    log = http.get(f"/api/firearms/{gun['id']}").json()["note_log"]
    assert log[0]["body"] == "secret-note-text" and len(log[0]["photos"]) == 1

    from datetime import date

    from app.db import connect
    from app.mqtt_pub import build_messages, collect_snapshot

    conn = connect(data_dir / "range_assistant.db")
    blob = json.dumps(build_messages(collect_snapshot(conn, date(2026, 12, 11), 90)))
    conn.close()
    assert "secret-note-text" not in blob


def test_deleting_a_gun_removes_note_photos(client):
    http, data_dir = client
    gun = http.post("/api/firearms", json={"make": "CZ", "model": "75", "serial": "SN-N-3"}).json()
    note = http.post(f"/api/firearms/{gun['id']}/notes", json={"body": "x"}).json()
    photo = http.post(f"/api/notes/{note['id']}/photos", files={"file": ("p.jpg", _jpeg(), "image/jpeg")}).json()
    http.delete(f"/api/firearms/{gun['id']}")
    assert not (data_dir / "files" / photo["filename"]).exists()
