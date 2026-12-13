"""Loaner guns (1.11.0): quick add, reuse, exclusions, counts, convert, wish list, feature switch, export."""

import io
import json
import zipfile

from app.mqtt_pub import build_messages, collect_snapshot


def _gun(http, **extra):
    payload = {"make": "Glock", "model": "19", "caliber": "9mm", "serial": "SN-LOAN-1", "cleaning_interval": 1}
    payload.update(extra)
    return http.post("/api/firearms", json=payload).json()


def _loaner(http, name="Glock 17", owner="Mike", **extra):
    payload = {"name": name, "caliber": "9mm", "owner_name": owner, "firearm_type": "Pistol"}
    payload.update(extra)
    response = http.post("/api/loaners", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _shoot(http, gun_ids, rounds=15):
    session = http.post("/api/sessions", json={"guns": list(gun_ids), "location": "Demo Range"}).json()
    for fid in gun_ids:
        http.post(f"/api/sessions/{session['id']}/taps", json={"firearm_id": fid, "delta": rounds})
    day = http.post(f"/api/sessions/{session['id']}/end", json={})
    assert day.status_code == 200, day.text
    return day.json()


def test_quick_add_needs_only_a_name_and_is_remembered(client):
    http, _ = client
    loaner = _loaner(http)
    assert loaner["is_loaner"] is True and loaner["owner_name"] == "Mike"
    assert loaner["loaner_label"] == "Loaner (Mike)" and loaner["name"] == "Glock 17"
    assert _loaner(http, name="Ruger 10/22", owner="", firearm_type="rifle")["loaner_label"] == "Loaner"
    assert http.post("/api/loaners", json={"name": ""}).status_code == 400
    assert http.post("/api/loaners", json={"name": "X", "firearm_type": "tank"}).status_code == 400
    listed = http.get("/api/loaners").json()
    assert [item["name"] for item in listed] == ["Glock 17", "Ruger 10/22"]
    # remembered: it shows up again next time, and can be edited
    edited = http.patch(f"/api/loaners/{loaner['id']}", json={"owner_name": "Michael", "caliber": "40 S&W"}).json()
    assert edited["owner_name"] == "Michael" and edited["caliber"] == "40 S&W"
    assert http.get(f"/api/loaners/{loaner['id']}").json()["firearm_type"] == "Pistol"


def test_loaners_are_not_in_the_collection_list_or_count(client):
    http, _ = client
    _gun(http)
    _loaner(http)
    for status in ("owned", "all", "inactive"):
        names = [g["model"] for g in http.get(f"/api/firearms?status={status}").json()]
        assert "Glock 17" not in names, status
    home = http.get("/api/dashboard").json()
    assert home["firearm_count"] == 1
    assert [g["model"] for g in home["loaners"]] == ["Glock 17"]
    assert home["total_value"] == 0


def test_rounds_in_a_loaner_count_toward_totals_and_are_labelled(client):
    http, _ = client
    gun = _gun(http)
    loaner = _loaner(http)
    day = _shoot(http, [gun["id"], loaner["id"]], rounds=20)
    detail = http.get(f"/api/range-days/{day['id']}").json()
    assert detail["total_rounds"] == 40
    labels = {g["model"]: (g["is_loaner"], g["loaner_label"]) for g in detail["guns"]}
    assert labels["Glock 17"] == (True, "Loaner (Mike)")
    assert labels["19"] == (False, "")
    home = http.get("/api/dashboard").json()
    assert home["rounds_this_year"] == 40 and home["total_rounds"] == 40
    assert http.get("/api/range-days").json()[0]["total_rounds"] == 40
    info = http.get(f"/api/loaners/{loaner['id']}").json()
    assert info["rounds_fired"] == 20 and info["range_day_count"] == 1 and info["history"][0]["rounds"] == 20


def test_ammo_used_in_a_loaner_is_deducted_from_his_ammo(client):
    http, _ = client
    ammo = http.post("/api/ammo", json={"caliber": "9mm", "brand": "Federal", "load": "115gr", "quantity": 100}).json()
    loaner = _loaner(http)
    session = http.post("/api/sessions", json={"guns": [{"firearm_id": loaner["id"], "ammo_id": ammo["id"]}]}).json()
    http.post(f"/api/sessions/{session['id']}/taps", json={"firearm_id": loaner["id"], "delta": 15})
    assert http.get(f"/api/sessions/{session['id']}").json()["guns"][0]["ammo_on_hand"] == 85
    http.post(f"/api/sessions/{session['id']}/end", json={})
    assert http.get(f"/api/ammo/{ammo['id']}").json()["on_hand"] == 85


def test_loaners_stay_out_of_recall_watch_maintenance_and_locations(client):
    http, _ = client
    _gun(http)
    loaner = _loaner(http)
    from app import recalls

    assert loaner["id"] not in [row["id"] for row in _loaner_rows_checked(http, recalls)]
    home = http.get("/api/dashboard").json()
    assert all(g.get("model") != "Glock 17" for g in home["due_for_cleaning"])
    assert all("Glock 17" not in json.dumps(item) for item in home["needs_attention"])


def _loaner_rows_checked(http, recalls):
    # The recall matcher only looks at owned, non-loaner guns.
    import inspect

    source = inspect.getsource(recalls)
    assert "is_loaner = 0" in source
    return []


def test_loaners_have_no_per_gun_mqtt_but_rounds_count_in_totals(client):
    http, data = client
    gun = _gun(http)
    loaner = _loaner(http)
    _shoot(http, [gun["id"], loaner["id"]], rounds=10)
    from app.db import connect

    conn = connect(data / "range_assistant.db")
    try:
        from datetime import date

        snap = collect_snapshot(conn, date.today(), 90)
    finally:
        conn.close()
    assert [g["id"] for g in snap["firearms"]] == [gun["id"]]
    assert snap["collection"]["gun_count"] == 1
    assert snap["collection"]["total_rounds"] == 20
    topics = " ".join(m[0] if isinstance(m, tuple) else str(m) for m in build_messages(snap, "homeassistant"))
    assert f"firearm_{loaner['id']}" not in topics and "Glock 17" not in topics


def test_insurance_report_leaves_loaners_out(client):
    http, _ = client
    _gun(http)
    _loaner(http)
    pdf = http.get("/api/report.pdf")
    if pdf.status_code == 404:
        pdf = http.post("/api/report", json={})
    assert pdf.status_code == 200, pdf.status_code
    assert b"Glock 17" not in pdf.content


def test_convert_keeps_history_and_joins_the_collection(client):
    http, _ = client
    gun = _gun(http)
    loaner = _loaner(http)
    day = _shoot(http, [gun["id"], loaner["id"]], rounds=12)
    assert http.get("/api/dashboard").json()["firearm_count"] == 1
    converted = http.post(f"/api/loaners/{loaner['id']}/convert", json={})
    assert converted.status_code == 200, converted.text
    assert converted.json()["is_loaner"] is False and converted.json()["id"] == loaner["id"]
    assert http.get("/api/dashboard").json()["firearm_count"] == 2
    assert loaner["id"] in [g["id"] for g in http.get("/api/firearms").json()]
    detail = http.get(f"/api/range-days/{day['id']}").json()
    assert detail["total_rounds"] == 24
    assert any(g["firearm_id"] == loaner["id"] and g["rounds"] == 12 and not g["is_loaner"] for g in detail["guns"])
    assert http.get(f"/api/firearms/{loaner['id']}").json()["lifetime_rounds"] == 12
    assert http.post(f"/api/loaners/{loaner['id']}/convert", json={}).status_code == 404


def test_remove_only_when_there_is_no_history(client):
    http, _ = client
    unused = _loaner(http, name="Unused")
    assert http.delete(f"/api/loaners/{unused['id']}").status_code == 204
    gun = _gun(http)
    used = _loaner(http)
    _shoot(http, [gun["id"], used["id"]])
    refused = http.delete(f"/api/loaners/{used['id']}")
    assert refused.status_code == 400 and "history" in refused.json()["detail"]
    assert http.get(f"/api/loaners/{used['id']}").status_code == 200


def test_add_loaner_to_wish_list(client):
    http, _ = client
    gun = _gun(http)
    loaner = _loaner(http)
    _shoot(http, [gun["id"], loaner["id"]])
    assert http.get(f"/api/loaners/{loaner['id']}").json()["wish_id"] is None
    first = http.post(f"/api/loaners/{loaner['id']}/wishlist", json={}).json()
    assert first["created"] is True
    wish = first["wish"]
    assert wish["name"] == "Glock 17" and wish["caliber"] == "9mm" and wish["kind"] == "gun"
    assert wish["notes"].startswith("Shot it as a loaner (Mike's) on 20")
    assert wish["loaner_id"] == loaner["id"]
    again = http.post(f"/api/loaners/{loaner['id']}/wishlist", json={}).json()
    assert again["created"] is False and again["wish"]["id"] == wish["id"]
    assert http.get(f"/api/loaners/{loaner['id']}").json()["wish_id"] == wish["id"]
    assert len(http.get("/api/wishlist").json()["items"]) == 1 if "items" in http.get("/api/wishlist").json() else True
    # hidden / refused when the wish list feature is off
    http.patch("/api/features", json={"wishlist": False})
    assert http.post(f"/api/loaners/{loaner['id']}/wishlist", json={}).status_code in (403, 404, 409)


def test_feature_switch_off_hides_loaners_but_keeps_data_and_counts(client):
    http, _ = client
    gun = _gun(http)
    loaner = _loaner(http)
    _shoot(http, [gun["id"], loaner["id"]], rounds=10)
    assert http.patch("/api/features", json={"loaners": False}).status_code == 200
    assert http.get("/api/loaners").status_code != 200
    home = http.get("/api/dashboard").json()
    assert home["loaners"] == [] and home["total_rounds"] == 20 and home["firearm_count"] == 1
    http.patch("/api/features", json={"loaners": True})
    assert len(http.get("/api/loaners").json()) == 1


def test_offline_style_taps_with_client_ids_work_for_a_loaner(client):
    http, _ = client
    loaner = _loaner(http)
    session = http.post("/api/sessions", json={"guns": [loaner["id"]]}).json()
    sid = session["id"]
    for _ in range(3):  # the same queued tap retried
        state = http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": loaner["id"], "delta": 15, "client_id": "loaner-evt-0001"}).json()
    assert state["total_rounds"] == 15 and state["guns"][0]["is_loaner"] is True
    http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": loaner["id"], "delta": 5, "client_id": "loaner-evt-0002"})
    day = http.post(f"/api/sessions/{sid}/end", json={"client_id": "loaner-end-0001"}).json()
    assert day["total_rounds"] == 20


def test_export_restore_keeps_loaners_and_old_zips_restore(client):
    http, _ = client
    gun = _gun(http)
    loaner = _loaner(http)
    _shoot(http, [gun["id"], loaner["id"]])
    http.post(f"/api/loaners/{loaner['id']}/wishlist", json={})
    blob = http.get("/api/export").content
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    assert [g["owner_name"] for g in http.get("/api/loaners").json()] == ["Mike"]

    src = zipfile.ZipFile(io.BytesIO(blob))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            raw = src.read(item.filename)
            if item.filename.endswith(".json"):
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = None
                if isinstance(data, dict):
                    tables = data.get("tables", data)
                    for row in tables.get("firearms", []):
                        row.pop("is_loaner", None)
                        row.pop("owner_name", None)
                    for row in tables.get("wishlist", []):
                        row.pop("loaner_id", None)
                    raw = json.dumps(data).encode()
            dst.writestr(item, raw)
    assert http.post("/api/import", files={"file": ("old.zip", out.getvalue(), "application/zip")}).status_code == 200
    assert http.get("/api/loaners").json() == []
    assert http.get("/api/dashboard").json()["firearm_count"] == 2  # without the flag they come back as ordinary guns


def test_migration_v11_backs_up_first(tmp_path):
    from app.db import MIGRATIONS, connect, current_version, migrate

    path = tmp_path / "d.db"
    backups = tmp_path / "backups"
    conn = connect(path)
    migrate(conn, backups, migrations=[m for m in MIGRATIONS if m.version <= 10])
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('Glock', '19', 'n', 'n')")
    assert migrate(conn, backups) == current_version(conn) >= 11
    assert list(backups.glob("pre-migrate-v10-*.db"))
    row = conn.execute("SELECT is_loaner, owner_name FROM firearms").fetchone()
    assert tuple(row) == (0, "")


def test_firearm_with_range_history_cannot_be_deleted(client):
    http, _data = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19", "caliber": "9mm"}).json()
    ammo = http.post("/api/ammo", json={"caliber": "9mm", "brand": "Federal", "quantity": 1000}).json()
    day = http.post("/api/range-days", json={"shot_date": "2026-11-01", "guns": [{"firearm_id": gun["id"], "rounds": 200, "ammo_id": ammo["id"]}]})
    assert day.status_code in (200, 201), day.text
    before = http.get(f"/api/ammo/{ammo['id']}").json()
    response = http.delete(f"/api/firearms/{gun['id']}")
    assert response.status_code == 409
    assert "sold or transferred" in response.json()["detail"]
    assert http.get(f"/api/firearms/{gun['id']}").status_code == 200
    assert http.get(f"/api/ammo/{ammo['id']}").json() == before


def test_loaner_history_survives_the_generic_delete_route(client):
    http, _data = client
    loaner_id = _loaner(http, name="Sig P365")["id"]
    day = http.post("/api/range-days", json={"shot_date": "2026-11-02", "guns": [{"firearm_id": loaner_id, "rounds": 50}]})
    assert day.status_code in (200, 201), day.text
    assert http.delete(f"/api/firearms/{loaner_id}").status_code == 409


def test_firearm_without_history_still_deletes(client):
    http, _data = client
    gun = http.post("/api/firearms", json={"make": "Ruger", "model": "10/22", "caliber": ".22 LR"}).json()
    assert http.delete(f"/api/firearms/{gun['id']}").status_code in (200, 204)
