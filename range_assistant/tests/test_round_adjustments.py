import io
import json
import zipfile


def _gun(http, **extra):
    payload = {"make": "Glock", "model": "19", "cleaning_interval": 500}
    payload.update(extra)
    return http.post("/api/firearms", json=payload).json()


def test_add_and_set_total_and_cleaning_logic(client):
    http, _ = client
    gun = _gun(http, prior_rounds=1000)
    http.post("/api/range-days", json={"shot_date": "2026-11-01", "guns": [{"firearm_id": gun["id"], "rounds": 100}]})
    http.post(f"/api/firearms/{gun['id']}/cleanings", json={"cleaned_at": "2026-11-15"})

    # Missed range day before the cleaning: lifetime only.
    before = http.post(f"/api/firearms/{gun['id']}/round-adjustments", json={"rounds": 200, "happened_on": "2026-11-10", "reason": "missed range day"})
    assert before.status_code == 201, before.text
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["lifetime_rounds"] == 1300 and detail["rounds_since_cleaning"] == 0

    # After the cleaning: lifetime and since cleaning.
    after = http.post(f"/api/firearms/{gun['id']}/round-adjustments", json={"rounds": 50, "happened_on": "2026-12-01"}).json()
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["lifetime_rounds"] == 1350 and detail["rounds_since_cleaning"] == 50

    # Set total stores the difference, not an overwrite.
    setter = http.post(f"/api/firearms/{gun['id']}/round-adjustments", json={"set_total": 1500, "happened_on": "2026-12-02"}).json()
    assert setter["rounds"] == 150 and setter["reason"] == "Set total to 1,500"
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["lifetime_rounds"] == 1500 and detail["rounds_since_cleaning"] == 200
    assert [item["id"] for item in detail["round_adjustments"]] == [setter["id"], after["id"], before.json()["id"]]

    # Edit and delete.
    http.patch(f"/api/round-adjustments/{after['id']}", json={"rounds": 75, "reason": "fixed"})
    assert http.get(f"/api/firearms/{gun['id']}").json()["lifetime_rounds"] == 1525
    assert http.delete(f"/api/round-adjustments/{setter['id']}").status_code == 204
    assert http.get(f"/api/firearms/{gun['id']}").json()["lifetime_rounds"] == 1375
    assert http.post(f"/api/firearms/{gun['id']}/round-adjustments", json={"rounds": -5000}).status_code == 400
    assert http.post(f"/api/firearms/{gun['id']}/round-adjustments", json={"rounds": 0}).status_code == 400


def test_adjustments_export_restore(client):
    http, _ = client
    gun = _gun(http)
    http.post(f"/api/firearms/{gun['id']}/round-adjustments", json={"rounds": 300, "happened_on": "2026-10-01", "reason": "Missed day"})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert data["round_adjustments"][0]["rounds"] == 300
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    assert http.get(f"/api/firearms/{gun['id']}").json()["lifetime_rounds"] == 300
