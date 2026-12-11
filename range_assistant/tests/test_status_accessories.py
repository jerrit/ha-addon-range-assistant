import io
import json
import zipfile

from pypdf import PdfReader


def _gun(http, **extra):
    payload = {"make": "Glock", "model": "19", "caliber": "9mm", "serial": "SN-1", "current_value": 500}
    payload.update(extra)
    response = http.post("/api/firearms", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_status_history_hides_non_owned_and_drops_value(client):
    http, _ = client
    keep = _gun(http)
    sold = _gun(http, make="Sig", model="P365", serial="SN-2", current_value=600)
    assert http.get("/api/dashboard").json()["total_value"] == 1100

    bad = http.post(f"/api/firearms/{sold['id']}/status", json={"status": "melted"})
    assert bad.status_code == 400
    result = http.post(
        f"/api/firearms/{sold['id']}/status",
        json={"status": "sold", "changed_on": "2026-11-01", "counterparty": "Buyer via FFL", "price": "550", "notes": "4473 done"},
    ).json()
    assert result["status"] == "sold"
    assert result["status_detail"]["counterparty"] == "Buyer via FFL"
    assert result["status_detail"]["price"] == 550.0

    owned = http.get("/api/firearms").json()
    assert [gun["id"] for gun in owned] == [keep["id"]]
    assert {gun["id"] for gun in http.get("/api/firearms?status=all").json()} == {keep["id"], sold["id"]}
    assert [gun["id"] for gun in http.get("/api/firearms?status=inactive").json()] == [sold["id"]]
    home = http.get("/api/dashboard").json()
    assert home["total_value"] == 500
    assert home["firearm_count"] == 1
    assert home["inactive_count"] == 1
    assert all(item["id"] != sold["id"] for item in home["needs_attention"] if item["type"] == "firearm")

    # Bought it back: history keeps both entries.
    back = http.post(f"/api/firearms/{sold['id']}/status", json={"status": "owned", "changed_on": "2026-12-01"}).json()
    assert [item["status"] for item in back["status_history"]] == ["owned", "sold"]
    assert http.get("/api/dashboard").json()["total_value"] == 1100


def test_accessories_roll_into_values_and_keep_move_history(client):
    http, _ = client
    a = _gun(http)
    b = _gun(http, make="CZ", model="P-10", serial="SN-3", current_value=None)
    optic = http.post(
        "/api/accessories",
        json={"kind": "Optic", "make": "Holosun", "model": "507C", "serial": "OPT-1", "current_value": 300, "firearm_id": a["id"]},
    )
    assert optic.status_code == 201, optic.text
    optic = optic.json()
    mags = http.post("/api/accessories", json={"kind": "Magazine", "make": "Magpul", "quantity": 6, "current_value": 90}).json()
    gun_a = http.get(f"/api/firearms/{a['id']}").json()
    assert gun_a["accessory_value"] == 300
    assert gun_a["total_value"] == 800
    assert gun_a["accessories"][0]["serial"] == "OPT-1"
    assert http.get("/api/dashboard").json()["total_value"] == 890

    moved = http.patch(f"/api/accessories/{optic['id']}", json={"firearm_id": b["id"], "moved_at": "2026-12-02", "move_note": "Swapped"}).json()
    assert moved["firearm_id"] == b["id"]
    swap = next(move for move in moved["moves"] if move["moved_at"] == "2026-12-02")
    assert swap["from_label"] == "Glock 19"
    assert swap["to_label"] == "CZ P-10"
    assert swap["notes"] == "Swapped"
    assert len(moved["moves"]) == 2  # attached on create, then moved
    assert http.get(f"/api/firearms/{b['id']}").json()["total_value"] == 300

    http.post(f"/api/firearms/{b['id']}/status", json={"status": "stolen"})
    assert http.get("/api/dashboard").json()["total_value"] == 590  # 500 + loose mags; optic went with the stolen gun

    http.delete(f"/api/firearms/{b['id']}")
    after = http.get(f"/api/accessories/{optic['id']}").json()
    assert after["firearm_id"] is None
    assert after["moves"][0]["notes"] == "Firearm deleted"
    assert http.get(f"/api/accessories/{mags['id']}").json()["quantity"] == 6


def test_theft_report_pdf_has_serials_status_and_accessories(client):
    http, _ = client
    gun = _gun(http, serial="SN-THEFT-4411", notes="Scratch on slide")
    http.post(f"/api/firearms/{gun['id']}/serials", json={"label": "Slide", "serial": "SLIDE-7788"})
    http.post("/api/accessories", json={"kind": "Light", "make": "Streamlight", "model": "TLR-7", "serial": "LIGHT-55", "firearm_id": gun["id"]})
    http.post(f"/api/firearms/{gun['id']}/status", json={"status": "stolen", "changed_on": "2026-12-03", "counterparty": "Vehicle break-in"})
    pdf = http.get(f"/api/firearms/{gun['id']}/theft-report.pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf.content)).pages)
    for needle in ("SN-THEFT-4411", "SLIDE-7788", "Stolen on 2026-12-03", "Vehicle break-in", "LIGHT-55", "Scratch on slide"):
        assert needle in text, needle
    other = _gun(http, serial="SN-OTHER-1")
    many = http.get(f"/api/theft-report.pdf?ids={gun['id']},{other['id']}")
    assert many.status_code == 200
    assert len(PdfReader(io.BytesIO(many.content)).pages) >= 3
    assert http.get("/api/theft-report.pdf?ids=").status_code == 400


def test_export_includes_status_and_accessories_and_old_zip_restores(client):
    http, _ = client
    gun = _gun(http)
    http.post(f"/api/firearms/{gun['id']}/status", json={"status": "transferred", "counterparty": "Brother"})
    acc = http.post("/api/accessories", json={"kind": "Optic", "make": "Aimpoint", "firearm_id": gun["id"]}).json()
    http.patch(f"/api/accessories/{acc['id']}", json={"firearm_id": None})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert data["firearms"][0]["status"] == "transferred"
    assert len(data["firearm_status_history"]) == 1
    assert len(data["accessories"]) == 1
    assert len(data["accessory_moves"]) == 2

    restored = http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")})
    assert restored.status_code == 200, restored.text
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["status"] == "transferred"
    assert len(http.get(f"/api/accessories/{acc['id']}").json()["moves"]) == 2

    old = {key: value for key, value in data.items() if key not in {"firearm_status_history", "accessories", "accessory_moves", "ammo", "ammo_adjustments"}}
    old["firearms"] = [{k: v for k, v in row.items() if k != "status"} for row in data["firearms"]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(old))
    restored = http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")})
    assert restored.status_code == 200, restored.text
    assert http.get(f"/api/firearms/{gun['id']}").json()["status"] == "owned"
    assert http.get("/api/accessories").json() == []


def test_index_busts_cache_with_version(client):
    http, _ = client
    from app.settings import APP_VERSION

    page = http.get("/").text
    assert f"app.js?v={APP_VERSION}-" in page
    assert "__ASSET_VERSION__" not in page
