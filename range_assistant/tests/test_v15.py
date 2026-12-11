import io
import json
import zipfile

from fastapi.testclient import TestClient


def _gun(http, **extra):
    payload = {"make": "Glock", "model": "19", "caliber": "9mm", "serial": "TEST-001", "current_value": 500}
    payload.update(extra)
    return http.post("/api/firearms", json=payload).json()


# privacy mode -------------------------------------------------------------

def test_privacy_mode_pref_round_trips_and_exports(client):
    http, _ = client
    assert http.get("/api/prefs").json()["privacy_mode"] is False
    assert http.patch("/api/prefs", json={"privacy_mode": True}).json()["privacy_mode"] is True
    blob = http.get("/api/export").content
    rows = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))["app_settings"]
    assert {"key": "privacy_mode", "value": "1"}.items() <= {k: v for r in rows if r["key"] == "privacy_mode" for k, v in r.items()}.items()
    http.patch("/api/prefs", json={"privacy_mode": False})
    http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")})
    assert http.get("/api/prefs").json()["privacy_mode"] is True


def test_privacy_mode_ui_masks(client):
    http, _ = client
    js = http.get("/static/js/app.js").text
    css = http.get("/static/css/app.css").text
    assert "function sv(" in js and "privacyOn" in js
    assert "body.privacy .serial-shot" in css


# PIN ----------------------------------------------------------------------

def test_pin_locks_api_and_unlocks(client):
    http, data = client
    _gun(http)
    assert http.get("/api/pin/status").json()["enabled"] is False
    assert http.put("/api/pin", json={"pin": "12"}).status_code == 400
    set_resp = http.put("/api/pin", json={"pin": "4321"})
    assert set_resp.status_code == 200 and set_resp.json()["token"]
    assert (data / "security.json").is_file()
    assert "4321" not in (data / "security.json").read_text()
    # the setting client keeps its cookie; a fresh client is locked
    assert http.get("/api/firearms").status_code == 200
    fresh = TestClient(http.app)
    assert fresh.get("/api/health").status_code == 200
    locked = fresh.get("/api/firearms")
    assert locked.status_code == 401 and locked.json()["locked"] is True
    assert fresh.get("/api/export").status_code == 401
    assert fresh.get("/api/photos/1").status_code == 401
    assert fresh.get("/").status_code == 200
    assert fresh.post("/api/pin/unlock", json={"pin": "0000"}).status_code == 403
    ok = fresh.post("/api/pin/unlock", json={"pin": "4321"})
    assert ok.status_code == 200
    assert fresh.get("/api/firearms").status_code == 200
    # header token works without the cookie
    bare = TestClient(http.app)
    assert bare.get("/api/firearms", headers={"X-RA-Unlock": ok.json()["token"]}).status_code == 200
    assert bare.get("/api/firearms", headers={"X-RA-Unlock": "123.bad"}).status_code == 401
    fresh.post("/api/pin/lock")
    assert fresh.get("/api/firearms").status_code == 401


def test_pin_rate_limit_and_change(client):
    http, _ = client
    http.put("/api/pin", json={"pin": "2468"})
    other = TestClient(http.app)
    for _ in range(5):
        assert other.post("/api/pin/unlock", json={"pin": "1111"}).status_code == 403
    slow = other.post("/api/pin/unlock", json={"pin": "2468"})
    assert slow.status_code == 429 and slow.json()["wait_seconds"] > 0
    http.app.state.pin._until = 0
    assert http.put("/api/pin", json={"pin": "13579", "current_pin": "0000"}).status_code == 400
    http.app.state.pin._until = 0
    http.app.state.pin._fails = 0
    old_token = http.cookies.get("ra_unlock")
    assert http.put("/api/pin", json={"pin": "13579", "current_pin": "2468"}).status_code == 200
    stale = TestClient(http.app)
    assert stale.get("/api/firearms", headers={"X-RA-Unlock": old_token}).status_code == 401
    assert http.request("DELETE", "/api/pin", json={"current_pin": "13579"}).json() == {"enabled": False}
    assert TestClient(http.app).get("/api/firearms").status_code == 200


def test_pin_not_in_backup_zip_and_restore_keeps_it(client):
    http, _ = client
    _gun(http)
    http.put("/api/pin", json={"pin": "5555"})
    blob = http.get("/api/export").content
    archive = zipfile.ZipFile(io.BytesIO(blob))
    assert "security.json" not in " ".join(archive.namelist())
    assert "pin_hash" not in archive.read("data.json").decode()
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    assert http.get("/api/pin/status").json()["enabled"] is True


def test_reset_pin_option_clears_pin(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("MQTT_ENABLED", "false")
    from app.main import create_app

    with TestClient(create_app()) as first:
        _gun(first)
        first.put("/api/pin", json={"pin": "9876"})
    monkeypatch.setenv("RESET_PIN", "true")
    with TestClient(create_app()) as second:
        status = second.get("/api/pin/status").json()
        assert status["enabled"] is False and status["reset_pin_on"] is True
        assert len(second.get("/api/firearms").json()) == 1
        refused = second.put("/api/pin", json={"pin": "1234"})
        assert refused.status_code == 400 and "reset_pin" in refused.json()["detail"]


# CSV import ---------------------------------------------------------------

SHEET = (
    "Manufacturer,Model,Cal,Serial #,Purchased,Price Paid,Insured Value,Storage,Notes\n"
    'Sig Sauer,P365,9mm,DEMO-100,4/12/2023,"$599.00",550,Main safe,Carry\n'
    "Ruger,10/22,.22 LR,DEMO-200,2019-06-01,299,,Main safe,\n"
    "Glock,19,9mm,TEST-001,,,,,already have it\n"
    "Henry,Big Boy,.357,DEMO-100,,,,,dup in file\n"
    "Smith & Wesson,,9mm,DEMO-300,13/45/2020,,,,bad date\n"
    ",,,,,,,,\n"
    "Benelli,M4,12 ga,DEMO-400,,1899.99,,Truck vault,\n"
)


def test_csv_suggests_mapping_and_dry_run_changes_nothing(client):
    http, _ = client
    _gun(http)
    resp = http.post("/api/import/csv", files={"file": ("guns.csv", SHEET.encode(), "text/csv")})
    assert resp.status_code == 200, resp.text
    plan = resp.json()
    assert plan["dry_run"] is True
    m = plan["mapping"]
    assert (m["make"], m["model"], m["caliber"], m["serial"]) == ("Manufacturer", "Model", "Cal", "Serial #")
    assert (m["purchase_date"], m["purchase_price"], m["current_value"], m["location"]) == ("Purchased", "Price Paid", "Insured Value", "Storage")
    assert plan["counts"] == {"create": 3, "skip": 2, "error": 1}
    by_line = {row["line"]: row for row in plan["rows"]}
    assert by_line[4]["status"] == "skip" and "Already in your collection" in by_line[4]["messages"][0]
    assert by_line[5]["status"] == "skip" and "row 2" in by_line[5]["messages"][0]
    assert by_line[6]["status"] == "error" and "date" in by_line[6]["messages"][0]
    assert sorted(plan["new_locations"]) == ["Main safe", "Truck vault"]
    assert len(http.get("/api/firearms").json()) == 1
    assert http.get("/api/locations").json() == [] or all(l["name"] not in ("Main safe",) for l in http.get("/api/locations").json())


def test_csv_apply_with_custom_mapping_and_backup(client):
    http, data = client
    _gun(http)
    first = http.post("/api/import/csv", files={"file": ("guns.csv", SHEET.encode(), "text/csv")}).json()
    mapping = dict(first["mapping"])
    mapping["current_value"] = None
    mapping["notes"] = "Notes"
    resp = http.post(
        "/api/import/csv",
        files={"file": ("guns.csv", SHEET.encode(), "text/csv")},
        data={"mapping": json.dumps(mapping), "dry_run": "false"},
    ).json()
    assert resp["applied"]["created"] == 3 and resp["applied"]["locations_created"] == 2
    assert list((data / "backups").glob("pre-csv-import-*.db"))
    guns = {g["model"]: g for g in http.get("/api/firearms").json()}
    sig = http.get(f"/api/firearms/{guns['P365']['id']}").json()
    assert sig["purchase_date"] == "2023-04-12" and sig["purchase_price"] == 599.0 and sig["current_value"] is None
    assert sig["location_name"] == "Main safe" and sig["notes"] == "Carry"
    assert http.get(f"/api/firearms/{guns['10/22']['id']}").json()["location_name"] == "Main safe"
    again = http.post("/api/import/csv", files={"file": ("guns.csv", SHEET.encode(), "text/csv")}, data={"dry_run": "true"}).json()
    assert again["counts"]["create"] == 0


def test_csv_rejects_bad_input(client):
    http, _ = client
    assert http.post("/api/import/csv", files={"file": ("x.csv", b"", "text/csv")}).status_code == 400
    assert http.post("/api/import/csv", files={"file": ("x.csv", b"Foo,Bar\n1,2\n", "text/csv")}).status_code == 400
    bad = http.post("/api/import/csv", files={"file": ("x.csv", b"Make,Model\nA,B\n", "text/csv")}, data={"mapping": json.dumps({"make": "Nope"})})
    assert bad.status_code == 400
    semi = http.post("/api/import/csv", files={"file": ("x.csv", "Make;Model;Serial\nCZ;P-10 C;DEMO-9\n".encode("cp1252"), "text/csv")}).json()
    assert semi["counts"]["create"] == 1
    nothing = http.post("/api/import/csv", files={"file": ("x.csv", b"Make,Model\n,\n", "text/csv")}, data={"dry_run": "false"})
    assert nothing.status_code == 400


# configurable insurance PDF ------------------------------------------------

def _pdf_text(blob: bytes) -> str:
    import os
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
        handle.write(blob)
    try:
        return subprocess.run(["pdftotext", handle.name, "-"], capture_output=True, text=True, check=True).stdout
    finally:
        os.unlink(handle.name)


def test_insurance_pdf_choose_guns_and_fields(client):
    http, _ = client
    a = _gun(http, purchase_price=450, purchased_from="Demo Outfitters")
    b = _gun(http, make="Ruger", model="LCP", serial="TEST-002", current_value=250)
    fields = http.get("/api/report/fields").json()
    assert {f["key"] for f in fields} >= {"serials", "values", "purchase", "locations", "licenses"}
    full = _pdf_text(http.get("/api/report.pdf").content)
    assert "TEST-001" in full and "TEST-002" in full and "$750.00" in full
    only = _pdf_text(http.get(f"/api/report.pdf?ids={b['id']}&fields=values").content)
    assert "LCP" in only and "Glock" not in only
    assert "TEST-002" not in only and "contains serial" not in only.lower()
    assert "$250.00" in only and "Demo Outfitters" not in only
    no_values = _pdf_text(http.get(f"/api/report.pdf?ids={a['id']}&fields=serials,purchase").content)
    assert "TEST-001" in no_values and "Demo Outfitters" in no_values and "$500.00" not in no_values
    assert http.get("/api/report.pdf?fields=bogus").status_code == 400
    assert http.get("/api/report.pdf?ids=999").status_code == 400
