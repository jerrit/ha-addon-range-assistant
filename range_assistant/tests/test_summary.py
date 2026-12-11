from pathlib import Path


def test_range_day_from_session_reports_session_and_lifetime(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19", "caliber": "9mm", "prior_rounds": 1000}).json()
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"]}]}).json()["id"]
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 15})
    day = http.post(f"/api/sessions/{sid}/end", json={}).json()
    detail = http.get(f"/api/range-days/{day['id']}").json()
    assert detail["session"]["id"] == sid
    assert detail["session"]["started_at"] and detail["session"]["ended_at"]
    assert detail["guns"][0]["lifetime_rounds"] == 1015


def test_manual_range_day_has_no_session(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Ruger", "model": "10/22"}).json()
    day = http.post("/api/range-days", json={"shot_date": "2026-11-01", "guns": [{"firearm_id": gun["id"], "rounds": 50}]}).json()
    assert http.get(f"/api/range-days/{day['id']}").json()["session"] is None


def test_summary_and_dark_thumbnail_styles_ship():
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    js = (root / "js" / "app.js").read_text()
    css = (root / "css" / "app.css").read_text()
    assert "function summaryView" in js and 'current.name === "range-detail"' in js
    assert ".sum-hero" in css and "--photo: #1f2732" in css
