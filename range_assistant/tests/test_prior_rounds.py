import io
import json
import zipfile
from datetime import date

from app.db import MIGRATIONS, connect, migrate
from app.mqtt_pub import build_messages, collect_snapshot


def test_prior_rounds_in_lifetime_not_in_cleaning(client):
    http, data_dir = client
    gun = http.post(
        "/api/firearms",
        json={"make": "Glock", "model": "19", "prior_rounds": 2000, "prior_rounds_as_of": "2026-01-01", "cleaning_interval": 500},
    ).json()
    assert gun["lifetime_rounds"] == 2000 and gun["lifetime_estimated"] is True
    assert gun["rounds_since_cleaning"] == 0 and gun["cleaning_due"] is False
    http.post("/api/range-days", json={"shot_date": "2026-12-01", "guns": [{"firearm_id": gun["id"], "rounds": 150}]})
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert (detail["lifetime_rounds"], detail["logged_rounds"], detail["rounds_since_cleaning"]) == (2150, 150, 150)
    assert http.get("/api/firearms").json()[0]["lifetime_rounds"] == 2150
    assert http.get("/api/dashboard").json()["total_rounds"] == 2150

    # The 'since last cleaning' estimate counts only until a cleaning is logged.
    http.patch(f"/api/firearms/{gun['id']}", json={"prior_since_cleaning": 400})
    assert http.get(f"/api/firearms/{gun['id']}").json()["rounds_since_cleaning"] == 550
    assert http.get(f"/api/firearms/{gun['id']}").json()["cleaning_due"] is True
    http.post(f"/api/firearms/{gun['id']}/cleanings", json={"cleaned_at": "2026-12-02"})
    after = http.get(f"/api/firearms/{gun['id']}").json()
    assert after["rounds_since_cleaning"] == 0 and after["lifetime_rounds"] == 2150

    # Quick edit from the gun page: only the baseline changes.
    quick = http.patch(f"/api/firearms/{gun['id']}", json={"prior_rounds": 3000, "prior_rounds_estimated": False}).json()
    assert quick["lifetime_rounds"] == 3150 and quick["lifetime_estimated"] is False and quick["make"] == "Glock"
    assert http.patch(f"/api/firearms/{gun['id']}", json={"prior_rounds": -5}).status_code == 400

    conn = connect(data_dir / "range_assistant.db")
    messages = dict(build_messages(collect_snapshot(conn, date(2026, 12, 11), 90)))
    conn.close()
    assert messages[f"range_assistant/firearm/{gun['id']}/lifetime_rounds"] == "3150"


def test_prior_rounds_export_and_old_zip(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Sig", "model": "P365", "prior_rounds": 800}).json()
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert data["firearms"][0]["prior_rounds"] == 800
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    assert http.get(f"/api/firearms/{gun['id']}").json()["lifetime_rounds"] == 800
    drop = ("prior_rounds", "prior_rounds_as_of", "prior_rounds_estimated", "prior_since_cleaning")
    data["firearms"] = [{k: v for k, v in row.items() if k not in drop} for row in data["firearms"]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")}).status_code == 200
    assert http.get(f"/api/firearms/{gun['id']}").json()["lifetime_rounds"] == 0


def test_migration_defaults_prior_rounds_to_zero(tmp_path):
    conn = connect(tmp_path / "t.db")
    migrate(conn, tmp_path / "b", migrations=[step for step in MIGRATIONS if step.version <= 4])
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('A', 'B', 'now', 'now')")
    conn.commit()
    migrate(conn, tmp_path / "b")
    row = conn.execute("SELECT prior_rounds, prior_rounds_estimated, prior_since_cleaning FROM firearms").fetchone()
    assert tuple(row) == (0, 1, None)
    conn.close()
