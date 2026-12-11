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


def test_range_day_counts_full_mag_taps_for_share(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19"}).json()
    sid = http.post("/api/sessions", json={"guns": [{"firearm_id": gun["id"]}]}).json()["id"]
    for payload in ({"delta": 15, "source": "mag"}, {"delta": 15, "source": "mag"}, {"delta": 5}, {"delta": -1, "source": "mag"}):
        assert http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], **payload}).status_code == 200
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gun["id"], "delta": 15, "source": "mag"})
    http.post(f"/api/sessions/{sid}/undo")
    day = http.post(f"/api/sessions/{sid}/end", json={}).json()
    detail = http.get(f"/api/range-days/{day['id']}").json()
    assert detail["guns"][0]["mags"] == 2 and detail["total_mags"] == 2
    assert detail["total_rounds"] == 34


def test_manual_range_day_has_no_mag_count(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Ruger", "model": "10/22"}).json()
    day = http.post("/api/range-days", json={"shot_date": "2026-11-01", "guns": [{"firearm_id": gun["id"], "rounds": 50}]}).json()
    detail = http.get(f"/api/range-days/{day['id']}").json()
    assert detail["total_mags"] is None and detail["guns"][0]["mags"] is None


def test_share_card_upload_goes_to_range_day_photos_without_exif(client):
    import io

    from PIL import Image
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19"}).json()
    day = http.post("/api/range-days", json={"shot_date": "2026-11-01", "guns": [{"firearm_id": gun["id"], "rounds": 50}]}).json()
    img = Image.new("RGB", (1080, 1350), (20, 22, 26))
    exif = Image.Exif(); exif[0x010F] = "PhoneMaker"
    buf = io.BytesIO(); img.save(buf, "JPEG", exif=exif.tobytes())
    res = http.post(f"/api/range-days/{day['id']}/photos", files={"file": ("range-day.jpg", buf.getvalue(), "image/jpeg")}, data={"caption": "Share card"})
    assert res.status_code == 201, res.text
    photos = http.get(f"/api/range-days/{day['id']}").json()["photos"]
    assert photos and photos[0]["caption"] == "Share card"
    stored = http.get(photos[0]["url"].lstrip("/") if not photos[0]["url"].startswith("/") else photos[0]["url"]).content
    assert b"PhoneMaker" not in stored


def test_share_editor_ships_and_never_draws_serials():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js").read_text()
    share = js[js.index("// --- Share range day"):]
    share = share.split("// --- 1.5.0")[0]
    assert "navigator.canShare" in share and "openShareViewer" in share and 'a.download' in share
    assert ".serial" not in share and "current_value" not in share and "license" not in share.lower().replace("license details are never", "")
    assert '["place", "Range name", false]' in share


def test_share_fits_names_instead_of_ellipsizing_and_mags_share_a_row_scale():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js").read_text()
    share = js[js.index("// --- Share range day"):]
    share = share.split("// --- 1.5.0")[0]
    assert "function fitLines" in share and "fitText(" not in share.replace("function fitText(", "")
    assert "function rowMagScale" in js and "magSvg(mag, { vbH })" in js
