"""Offline-safe Range Mode, server side: retried events never count twice."""

import io
import json
import zipfile

from app.db import MIGRATIONS, connect, current_version, migrate


def _setup(http):
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19", "caliber": "9mm", "serial": "SN-OFF-1"}).json()
    session = http.post("/api/sessions", json={"guns": [gun["id"]], "location": "Demo Range"}).json()
    return gun["id"], session["id"]


def _tap(http, sid, gid, cid, delta=15, **extra):
    return http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gid, "delta": delta, "client_id": cid, **extra})


def test_v10_adds_the_event_table_backs_up_first_and_keeps_data(tmp_path):
    path = tmp_path / "d.db"
    backups = tmp_path / "backups"
    conn = connect(path)
    v9 = [step for step in MIGRATIONS if step.version <= 9]
    assert migrate(conn, backups, migrations=v9) == 9
    conn.execute("INSERT INTO range_sessions (status, started_at, location, created_at) VALUES ('active', '2026-01-01T10:00:00', 'R', 'now')")
    assert migrate(conn, backups) == max(step.version for step in MIGRATIONS) >= 10
    assert list(backups.glob("pre-migrate-v9-*.db")), "the v9 database is copied before v10 runs"
    cols = [row[1] for row in conn.execute("PRAGMA table_info(range_session_events)")]
    assert cols == ["id", "session_id", "client_id", "kind", "tap_id", "target", "created_at"]
    assert conn.execute("SELECT COUNT(*) FROM range_sessions").fetchone()[0] == 1
    assert migrate(conn, backups) == current_version(conn)  # idempotent


def test_retried_tap_counts_once(client):
    http, _ = client
    gid, sid = _setup(http)
    first = _tap(http, sid, gid, "evt-0001-aaaa")
    assert first.status_code == 200 and first.json()["total_rounds"] == 15
    for _ in range(3):
        again = _tap(http, sid, gid, "evt-0001-aaaa")
        assert again.status_code == 200 and again.json()["total_rounds"] == 15
    assert _tap(http, sid, gid, "evt-0002-bbbb", 5).json()["total_rounds"] == 20
    # No client id still works as before (older clients).
    assert http.post(f"/api/sessions/{sid}/taps", json={"firearm_id": gid, "delta": 1}).json()["total_rounds"] == 21
    assert http.get(f"/api/sessions/{sid}").json()["tap_count"] == 3


def test_malfunction_tap_is_idempotent(client):
    http, _ = client
    gid, sid = _setup(http)
    body = {"firearm_id": gid, "kind": "malfunction", "type": "ftf", "client_id": "malf-0001-aaaa"}
    http.post(f"/api/sessions/{sid}/taps", json=body)
    state = http.post(f"/api/sessions/{sid}/taps", json=body).json()
    assert state["total_malfunctions"] == 1


def test_bad_client_ids_and_cross_session_ids_are_refused(client):
    http, _ = client
    gid, sid = _setup(http)
    assert _tap(http, sid, gid, "x").status_code == 400
    assert _tap(http, sid, gid, "has spaces in it!").status_code == 400
    assert _tap(http, sid, gid, "evt-0001-aaaa").status_code == 200
    http.post(f"/api/sessions/{sid}/end", json={})
    gid2 = http.post("/api/firearms", json={"make": "S", "model": "W", "caliber": "9mm", "serial": "SN-OFF-2"}).json()["id"]
    sid2 = http.post("/api/sessions", json={"guns": [gid2]}).json()["id"]
    assert _tap(http, sid2, gid2, "evt-0001-aaaa").status_code == 409


def test_undo_by_client_id_is_idempotent_and_exact(client):
    http, _ = client
    gid, sid = _setup(http)
    _tap(http, sid, gid, "evt-0001-aaaa", 15)
    _tap(http, sid, gid, "evt-0002-bbbb", 10)
    _tap(http, sid, gid, "evt-0003-cccc", 5)
    # Undo the middle one by name, twice: only 10 comes off.
    for _ in range(2):
        state = http.post(f"/api/sessions/{sid}/undo", json={"client_id": "undo-0001-aaaa", "target": "evt-0002-bbbb"}).json()
        assert state["total_rounds"] == 20
    # A different undo event on the same target is also a no-op.
    assert http.post(f"/api/sessions/{sid}/undo", json={"client_id": "undo-0002-bbbb", "target": "evt-0002-bbbb"}).json()["total_rounds"] == 20
    assert [t["client_id"] for t in http.get(f"/api/sessions/{sid}").json()["recent_taps"]] == ["evt-0003-cccc", "evt-0001-aaaa"]


def test_undo_that_arrives_before_its_tap_cancels_it(client):
    http, _ = client
    gid, sid = _setup(http)
    http.post(f"/api/sessions/{sid}/undo", json={"client_id": "undo-0001-aaaa", "target": "evt-late-0001"})
    state = _tap(http, sid, gid, "evt-late-0001", 15).json()
    assert state["total_rounds"] == 0 and state["tap_count"] == 0
    assert _tap(http, sid, gid, "evt-late-0001", 15).json()["total_rounds"] == 0


def test_undo_by_server_tap_id_and_legacy_undo(client):
    http, _ = client
    gid, sid = _setup(http)
    _tap(http, sid, gid, "evt-0001-aaaa", 15)
    _tap(http, sid, gid, "evt-0002-bbbb", 10)
    recent = http.get(f"/api/sessions/{sid}").json()["recent_taps"]
    older = recent[1]["id"]
    for _ in range(2):
        assert http.post(f"/api/sessions/{sid}/undo", json={"tap_id": older}).json()["total_rounds"] == 10
    assert http.post(f"/api/sessions/{sid}/undo").json()["total_rounds"] == 0
    assert http.post(f"/api/sessions/{sid}/undo").status_code == 400


def test_reused_row_ids_do_not_confuse_events(client):
    http, _ = client
    gid, sid = _setup(http)
    _tap(http, sid, gid, "evt-0001-aaaa", 15)
    http.post(f"/api/sessions/{sid}/undo")  # legacy undo frees the row id
    _tap(http, sid, gid, "evt-0002-bbbb", 7)  # SQLite may reuse that id
    taps = http.get(f"/api/sessions/{sid}").json()["recent_taps"]
    assert [(t["client_id"], t["delta"]) for t in taps] == [("evt-0002-bbbb", 7)]
    assert _tap(http, sid, gid, "evt-0001-aaaa", 15).json()["total_rounds"] == 7  # replay of the undone tap is not re-added


def test_removing_a_gun_forgets_its_taps_cleanly(client):
    http, _ = client
    gid, sid = _setup(http)
    g2 = http.post("/api/firearms", json={"make": "S", "model": "W", "caliber": "9mm", "serial": "SN-OFF-3"}).json()["id"]
    http.post(f"/api/sessions/{sid}/guns", json={"firearm_id": g2})
    _tap(http, sid, g2, "evt-0001-aaaa", 9)
    http.delete(f"/api/sessions/{sid}/guns/{g2}")
    _tap(http, sid, gid, "evt-0002-bbbb", 3)
    assert http.get(f"/api/sessions/{sid}").json()["total_rounds"] == 3


def test_end_is_idempotent_and_a_pending_end_completes_after_the_queue(client):
    http, _ = client
    gid, sid = _setup(http)
    _tap(http, sid, gid, "evt-0001-aaaa", 15)
    _tap(http, sid, gid, "evt-0002-bbbb", 10)
    # The phone was offline, then sends: queued taps first, then the end, with retries of each.
    _tap(http, sid, gid, "evt-0002-bbbb", 10)
    first = http.post(f"/api/sessions/{sid}/end", json={"client_id": "end-0001-aaaa"})
    assert first.status_code == 200, first.text
    day = first.json()
    again = http.post(f"/api/sessions/{sid}/end", json={"client_id": "end-0001-aaaa"})
    assert again.status_code == 200 and again.json()["id"] == day["id"]
    assert day["total_rounds"] == 25
    assert len(http.get("/api/range-days").json()) == 1
    # A tap retry that lands after the end is a harmless no-op for a known event...
    assert _tap(http, sid, gid, "evt-0001-aaaa", 15).status_code == 200
    # ...and a new tap on an ended session is refused.
    assert _tap(http, sid, gid, "evt-9999-zzzz", 1).status_code == 409
    # A plain end without an id still reports the conflict.
    assert http.post(f"/api/sessions/{sid}/end", json={}).status_code == 409
    assert http.get(f"/api/sessions/{sid}").json()["range_day_id"] == day["id"]


def test_two_devices_never_double_count(client):
    http, _ = client
    gid, sid = _setup(http)
    # Device A and device B each tap, then both flush everything again after a reconnect.
    a = [("a-evt-00001", 15), ("a-evt-00002", 5)]
    b = [("b-evt-00001", 10)]
    for cid, delta in a + b + a + b:
        _tap(http, sid, gid, cid, delta)
    assert http.get(f"/api/sessions/{sid}").json()["total_rounds"] == 30


def test_events_survive_export_and_restore(client):
    http, _ = client
    gid, sid = _setup(http)
    _tap(http, sid, gid, "evt-0001-aaaa", 15)
    blob = http.get("/api/export").content
    restored = http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")})
    assert restored.status_code == 200, restored.text
    sid = http.get("/api/sessions/active").json()["session"]["id"]
    # A phone retrying after the restore still cannot double count.
    assert _tap(http, sid, gid, "evt-0001-aaaa", 15).json()["total_rounds"] == 15


def test_old_backup_without_events_still_restores(client):
    http, _ = client
    gid, sid = _setup(http)
    _tap(http, sid, gid, "evt-0001-aaaa", 15)
    blob = http.get("/api/export").content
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
                    tables.pop("range_session_events", None)
                    raw = json.dumps(data).encode()
            dst.writestr(item, raw)
    restored = http.post("/api/import", files={"file": ("old.zip", out.getvalue(), "application/zip")})
    assert restored.status_code == 200, restored.text
    assert http.get("/api/sessions/active").json()["session"]["total_rounds"] == 15
