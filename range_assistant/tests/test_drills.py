"""Shot timer and drills: migration, feature switch, drills, runs, personal bests, range days and backups."""

import io
import json
import zipfile

from tests.test_loaners import _gun


def _run(http, **extra):
    payload = {"drill_key": "drill.bill", "shots_ms": [1500, 1750, 2000, 2250, 2500, 2750], "score": 6}
    payload.update(extra)
    response = http.post("/api/drill-runs", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_migration_v15_is_additive_and_reruns_cleanly(tmp_path):
    from app.db import MIGRATIONS, connect, current_version, migrate

    conn = connect(tmp_path / "d.db")
    backups = tmp_path / "backups"
    migrate(conn, backups, migrations=[m for m in MIGRATIONS if m.version <= 14])
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('Test', 'One', 'n', 'n')")
    assert migrate(conn, backups) == current_version(conn) >= 15
    assert list(backups.glob("pre-migrate-v14-*.db"))
    assert conn.execute("SELECT COUNT(*) FROM firearms").fetchone()[0] == 1
    for table in ("drills", "drill_runs"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert migrate(conn, backups) == current_version(conn)


def test_feature_switch_gates_the_drill_api(client):
    http, _ = client
    gun = _gun(http)
    items = {f["id"]: f for f in http.get("/api/features").json()["features"]}
    assert items["shot_timer"]["enabled"] is True
    http.patch("/api/features", json={"shot_timer": False})
    assert http.get("/api/drills").status_code == 404
    assert http.get("/api/drill-runs").status_code == 404
    assert http.get(f"/api/firearms/{gun['id']}/drill-bests").status_code == 404
    assert http.get(f"/api/firearms/{gun['id']}").status_code == 200
    http.patch("/api/features", json={"shot_timer": True})
    assert http.get("/api/drills").status_code == 200


def test_built_in_drills_and_custom_drill_crud(client):
    http, _ = client
    library = http.get("/api/drills").json()
    keys = [d["key"] for d in library["drills"]]
    assert keys[:3] == ["drill.bill", "drill.elpres", "drill.dot"]
    assert library["free"]["key"] == "free"
    bill = library["drills"][0]
    assert bill["shots"] == 6 and bill["best_by"] == "time" and bill["best"] is None

    assert http.post("/api/drills", json={"name": ""}).status_code == 400
    assert http.post("/api/drills", json={"name": "HF", "best_by": "hit_factor"}).status_code == 400
    assert http.post("/api/drills", json={"name": "Bad", "best_by": "fastest"}).status_code == 400
    made = http.post("/api/drills", json={"name": "Failure drill", "shots": 3, "par_ms": 3000, "max_score": 3}).json()
    assert made["key"] == f"custom:{made['id']}" and made["custom"] is True and made["score_label"] == "Hits"
    changed = http.patch(f"/api/drills/{made['id']}", json={"par_ms": 2500, "notes": "Two body, one head"}).json()
    assert changed["par_ms"] == 2500 and changed["name"] == "Failure drill"
    assert made["key"] in [d["key"] for d in http.get("/api/drills").json()["drills"]]

    run = _run(http, drill_key=made["key"], shots_ms=[1100, 1400, 1900], score=3)
    assert run["drill_name"] == "Failure drill" and run["par_ms"] == 2500
    assert http.delete(f"/api/drills/{made['id']}").status_code == 204
    assert http.patch(f"/api/drills/{made['id']}", json={"name": "x"}).status_code == 404
    # The run stays, named, but no longer belongs to a drill.
    left = http.get("/api/drill-runs").json()
    assert [r["drill_name"] for r in left] == ["Failure drill"]
    assert http.post("/api/drill-runs", json={"drill_key": made["key"], "score": 1}).status_code == 404


def test_run_validation_and_derived_numbers(client):
    http, _ = client
    bad = [
        {"drill_key": "drill.nope", "score": 1},
        {"drill_key": "drill.bill"},
        {"drill_key": "drill.bill", "shots_ms": [500, 400]},
        {"drill_key": "drill.bill", "shots_ms": "1,2"},
        {"drill_key": "drill.bill", "score": 7},
        {"drill_key": "drill.bill", "time_ms": 1000, "shots_ms": [1500]},
        {"drill_key": "drill.bill", "time_ms": 4_000_000},
        {"drill_key": "drill.bill", "score": 3, "run_at": "yesterday"},
        {"drill_key": "drill.bill", "score": 3, "client_id": "x" * 200},
    ]
    for payload in bad:
        assert http.post("/api/drill-runs", json=payload).status_code == 400, payload
    assert http.post("/api/drill-runs", json={"drill_key": "drill.bill", "score": 3, "firearm_id": 999}).status_code == 404
    assert http.post("/api/drill-runs", json={"drill_key": "drill.bill", "score": 3, "session_id": 999}).status_code == 404

    run = _run(http, shots_ms=[1200, 1450, 1700])
    assert run["time_ms"] == 1700 and run["first_shot_ms"] == 1200 and run["splits_ms"] == [250, 250]
    assert run["shot_count"] == 3 and run["distance"] == "7 yd" and run["range_day_id"] is None
    elpres = _run(http, drill_key="drill.elpres", shots_ms=[], time_ms=8000, score=48)
    assert elpres["hit_factor"] == 6.0
    free = _run(http, drill_key="free", shots_ms=[900], score=None)
    assert free["drill_name"] == "Free timer" and free["personal_best"] is None

    patched = http.patch(f"/api/drill-runs/{run['id']}", json={"score": 5, "notes": "Low left"}).json()
    assert patched["score"] == 5 and patched["notes"] == "Low left"
    assert http.patch(f"/api/drill-runs/{run['id']}", json={"score": 9}).status_code == 400
    assert http.delete(f"/api/drill-runs/{run['id']}").status_code == 204
    assert http.delete(f"/api/drill-runs/{run['id']}").status_code == 404


def test_a_retried_run_is_saved_once(client):
    http, _ = client
    first = _run(http, client_id="run-abcdefghijklmnopqrstuvwx")
    again = http.post("/api/drill-runs", json={"drill_key": "drill.bill", "score": 2, "client_id": "run-abcdefghijklmnopqrstuvwx"})
    assert again.status_code == 201
    assert again.json()["id"] == first["id"] and again.json()["already"] is True and again.json()["score"] == 6
    assert len(http.get("/api/drill-runs").json()) == 1


def test_personal_bests_per_gun_and_overall(client):
    http, _ = client
    glock = _gun(http, serial="SN-DRILL-1")
    ruger = _gun(http, make="Ruger", model="Mark IV", serial="SN-DRILL-2")

    first = _run(http, firearm_id=glock["id"], shots_ms=[1500, 1800, 2100, 2400, 2700, 3000])
    assert first["personal_best"] == {"gun": True, "overall": True, "previous": None}
    slower = _run(http, firearm_id=glock["id"], shots_ms=[1600, 2000, 2400, 2800, 3200, 3600])
    assert slower["personal_best"] is None
    # A faster run with a miss doesn't count for a time drill with a top score.
    dirty = _run(http, firearm_id=glock["id"], shots_ms=[1000, 1200, 1400, 1600, 1800, 2000], score=5)
    assert dirty["personal_best"] is None
    clean = _run(http, firearm_id=glock["id"], shots_ms=[1200, 1400, 1600, 1800, 2000, 2200])
    assert clean["personal_best"]["gun"] is True and clean["personal_best"]["previous"]["time_ms"] == 3000
    other = _run(http, firearm_id=ruger["id"], shots_ms=[1400, 1700, 2000, 2300, 2600, 2900])
    assert other["personal_best"] == {"gun": True, "overall": False, "previous": None}

    bill = http.get("/api/drills").json()["drills"][0]
    assert bill["best"]["time_ms"] == 2200 and bill["runs"] == 5

    dot1 = _run(http, drill_key="drill.dot", firearm_id=glock["id"], shots_ms=[], score=44)
    dot2 = _run(http, drill_key="drill.dot", firearm_id=glock["id"], shots_ms=[], score=47)
    assert dot1["personal_best"]["gun"] and dot2["personal_best"]["previous"]["score"] == 44
    assert _run(http, drill_key="drill.dot", firearm_id=glock["id"], shots_ms=[], score=40)["personal_best"] is None

    hf1 = _run(http, drill_key="drill.elpres", firearm_id=glock["id"], shots_ms=[], time_ms=10000, score=50)
    hf2 = _run(http, drill_key="drill.elpres", firearm_id=glock["id"], shots_ms=[], time_ms=7000, score=40)
    assert hf1["personal_best"]["gun"] and hf2["personal_best"]["gun"]  # 5.00 then 5.71

    bests = {b["drill_key"]: b for b in http.get(f"/api/firearms/{glock['id']}/drill-bests").json()}
    assert bests["drill.bill"]["best"]["time_ms"] == 2200
    assert bests["drill.dot"]["best"]["score"] == 47
    assert bests["drill.elpres"]["best"]["time_ms"] == 7000
    assert [b["drill_key"] for b in http.get(f"/api/firearms/{ruger['id']}/drill-bests").json()] == ["drill.bill"]
    assert http.get("/api/firearms/999/drill-bests").status_code == 404


def test_runs_in_range_mode_join_the_range_day(client):
    http, _ = client
    gun = _gun(http)
    session = http.post("/api/sessions", json={"guns": [gun["id"]], "location": "Demo Range"}).json()
    http.post(f"/api/sessions/{session['id']}/taps", json={"firearm_id": gun["id"], "delta": 12})
    during = _run(http, firearm_id=gun["id"], session_id=session["id"])
    assert during["session_id"] == session["id"] and during["range_day_id"] is None
    day = http.post(f"/api/sessions/{session['id']}/end", json={}).json()
    # Saved later from the phone's queue: it still lands on that range day.
    late = _run(http, firearm_id=gun["id"], session_id=session["id"], client_id="run-zyxwvutsrqponmlkjihgfedc")
    assert late["range_day_id"] == day["id"]
    on_day = http.get(f"/api/drill-runs?range_day_id={day['id']}").json()
    assert {r["id"] for r in on_day} == {during["id"], late["id"]}
    assert http.get(f"/api/drill-runs?firearm_id={gun['id']}&drill=drill.bill&limit=1").json()[0]["id"] == late["id"]
    loose = _run(http, firearm_id=gun["id"])
    assert loose["range_day_id"] is None
    assert http.get("/api/drill-runs?limit=0").status_code in (200, 400, 422)

    http.delete(f"/api/range-days/{day['id']}")
    assert all(r["range_day_id"] is None for r in http.get("/api/drill-runs").json())


def test_export_restore_keeps_drills_and_old_backups_restore(client):
    http, _ = client
    gun = _gun(http)
    made = http.post("/api/drills", json={"name": "Mozambique", "shots": 3, "max_score": 3}).json()
    _run(http, drill_key=made["key"], firearm_id=gun["id"], shots_ms=[1000, 1300, 2100], score=3, client_id="run-aaaaaaaaaaaaaaaaaaaaaaaa")
    _run(http, firearm_id=gun["id"])
    blob = http.get("/api/export").content
    http.delete(f"/api/drills/{made['id']}")
    for run in http.get("/api/drill-runs").json():
        http.delete(f"/api/drill-runs/{run['id']}")
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    runs = http.get("/api/drill-runs").json()
    assert sorted(r["drill_name"] for r in runs) == ["Bill Drill", "Mozambique"]
    moz = next(r for r in runs if r["drill_name"] == "Mozambique")
    assert moz["shots_ms"] == [1000, 1300, 2100] and moz["drill_id"] == made["id"] and moz["firearm_id"] == gun["id"]
    assert any(d["key"] == made["key"] for d in http.get("/api/drills").json()["drills"])

    def rewrite(change):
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
                        change(data.get("tables", data))
                        raw = json.dumps(data).encode()
                dst.writestr(item, raw)
        return out.getvalue()

    def drop(tables):
        tables.pop("drills", None)
        tables.pop("drill_runs", None)

    old = rewrite(drop)
    assert http.post("/api/import", files={"file": ("old.zip", old, "application/zip")}).status_code == 200
    assert http.get("/api/drill-runs").json() == []

    def corrupt(tables):
        for row in tables.get("drill_runs", []):
            row["shots_ms"] = "not json"

    assert http.post("/api/import", files={"file": ("bad.zip", rewrite(corrupt), "application/zip")}).status_code == 400


def test_guide_links_drills_to_the_timer(client):
    http, _ = client
    items = {item["id"]: item for section in http.get("/api/range-guide").json()["sections"] for item in section["items"]}
    assert "drill.elpres" in items
    for key in ("drill.bill", "drill.dot", "drill.elpres"):
        assert any(call.get("href") == f"#/timer?drill={key}" for call in items[key]["app"]), key
    http.patch("/api/features", json={"shot_timer": False})
    items = {item["id"]: item for section in http.get("/api/range-guide").json()["sections"] for item in section["items"]}
    assert not any("timer" in (call.get("href") or "") for call in items["drill.bill"]["app"])


def test_page_loads_the_timer_script_before_the_app():
    from pathlib import Path

    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text()
    assert html.index("js/shottimer.js") < html.index("js/app.js")
    css = (Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "app.css").read_text()
    assert "body.off-shot_timer .f-shot_timer" in css
