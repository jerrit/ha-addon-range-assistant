"""1.9.0: Home Assistant backup hooks, the consistent copy, and the Backups status card."""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

from app import ha_backup
from app.db import connect, migrate

ROOT = Path(__file__).resolve().parents[1]


def _make_db(data: Path) -> sqlite3.Connection:
    conn = connect(data / "range_assistant.db")
    migrate(conn, data / "backups")
    conn.execute("CREATE TABLE IF NOT EXISTS counter (id INTEGER PRIMARY KEY, n INTEGER NOT NULL)")
    conn.execute("INSERT INTO counter (id, n) VALUES (1, 0)")
    return conn


def _rows(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT n FROM counter WHERE id = 1").fetchone()[0]
    finally:
        conn.close()


def _hook(data: Path, action: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, DATA_DIR=str(data))
    return subprocess.run([sys.executable, "-m", "app.ha_backup", action], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False)


def test_pre_hook_writes_a_consistent_copy_while_writes_are_happening(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    writer = _make_db(data)
    stop = threading.Event()
    errors = []

    def churn():
        conn = connect(data / "range_assistant.db")
        try:
            while not stop.is_set():
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("UPDATE counter SET n = n + 1 WHERE id = 1")
                conn.execute("UPDATE counter SET n = n + 1 WHERE id = 1")  # two steps: a torn copy would show an odd count
                conn.execute("COMMIT")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)
        finally:
            conn.close()

    thread = threading.Thread(target=churn)
    thread.start()
    try:
        time.sleep(0.2)
        for _ in range(4):
            done = _hook(data, "pre")
            assert done.returncode == 0, done.stderr
            snap = ha_backup.snapshot_path(data)
            assert snap.is_file()
            check = sqlite3.connect(snap)
            assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            check.close()
            assert _rows(snap) % 2 == 0  # never caught between the two updates
            assert not list((data / "ha-backup").glob("*.partial"))
    finally:
        stop.set()
        thread.join(10)
        writer.close()
    assert errors == []
    assert _rows(ha_backup.snapshot_path(data)) > 0


def test_pre_hook_records_the_time_and_post_hook_keeps_the_copy(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _make_db(data).close()
    assert ha_backup.last_captured(data)["captured_at"] is None
    assert _hook(data, "pre").returncode == 0
    stamp = json.loads((data / "ha-backup" / "last-captured.json").read_text())
    assert stamp["captured_at"].endswith("Z") and stamp["stale"] is False
    assert _hook(data, "post").returncode == 0
    assert ha_backup.snapshot_path(data).is_file()
    assert _hook(data, "nonsense").returncode == 2


def test_pre_hook_on_an_empty_data_folder_succeeds(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    assert _hook(data, "pre").returncode == 0
    assert ha_backup.last_captured(data)["captured_at"]


def test_pre_hook_keeps_the_previous_copy_if_the_database_cannot_be_read(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _make_db(data).close()
    assert ha_backup.pre(data) == 0
    good = ha_backup.snapshot_path(data).read_bytes()
    (data / "range_assistant.db").write_bytes(b"this is not a database" * 100)
    assert ha_backup.pre(data) == 0
    assert ha_backup.snapshot_path(data).read_bytes() == good
    assert ha_backup.last_captured(data)["stale"] is True


def test_pre_hook_fails_loudly_when_there_is_no_good_copy_at_all(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "range_assistant.db").write_bytes(b"this is not a database" * 100)
    assert ha_backup.pre(data) == 1


def test_start_restores_the_copy_when_the_live_database_is_missing(client):
    http, data = client
    http.post("/api/firearms", json={"make": "Ruger", "model": "LCP", "serial": "SN-BK-1"})
    assert ha_backup.pre(data) == 0
    # What a restore from a Home Assistant backup looks like: the live files were excluded.
    for suffix in ("", "-wal", "-shm"):
        Path(str(data / "range_assistant.db") + suffix).unlink(missing_ok=True)
    assert ha_backup.recover_on_start(data) == "missing"
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as again:
        guns = again.get("/api/firearms?status=all").json()
        assert [g["serial"] for g in guns] == ["SN-BK-1"]


def test_start_leaves_a_healthy_live_database_alone(client):
    http, data = client
    http.post("/api/firearms", json={"make": "Ruger", "model": "LCP"})
    assert ha_backup.pre(data) == 0
    http.post("/api/firearms", json={"make": "Glock", "model": "19"})
    assert ha_backup.recover_on_start(data) is None
    assert len(http.get("/api/firearms?status=all").json()) == 2


def test_status_endpoint_and_export_time(client):
    http, data = client
    status = http.get("/api/backups/status").json()
    assert status["included_in_ha_backups"] is True
    assert status["last_captured_at"] and status["last_capture_source"] == "startup" and status["last_export_at"] is None
    assert _hook(data, "pre").returncode == 0
    assert http.get("/api/export").status_code == 200
    status = http.get("/api/backups/status").json()
    assert status["last_captured_at"] and status["last_export_at"] and status["snapshot_present"] is True


def test_export_time_is_in_the_backup_zip_and_survives_restore(client):
    import io
    import zipfile

    http, _ = client
    http.get("/api/export")
    blob = http.get("/api/export").content  # this export contains the time of the previous one
    rows = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))["app_settings"]
    assert any(row["key"] == "last_export_at" for row in rows)


def test_config_uses_hot_backups_with_hooks_and_excludes_only_the_right_files():
    config = (ROOT / "config.yaml").read_text(encoding="utf-8")
    assert "backup: cold" not in config  # hot is the Supervisor default
    assert "backup_pre: python -m app.ha_backup pre" in config
    assert "backup_post: python -m app.ha_backup post" in config
    for pattern in ('"range_assistant.db"', '"range_assistant.db-wal"', '"range_assistant.db-shm"', '"thumbs/*"', '"tmp/*"'):
        assert pattern in config, pattern
    for kept in ("files", "security.json", "options.json", "backups"):
        assert f'"{kept}' not in config.split("backup_exclude:")[1], kept


def test_backup_status_card_is_in_the_ui_and_is_not_a_feature_switch():
    js = (ROOT / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "Included in Home Assistant backups. Last captured:" in js
    assert "api/backups/status" in js and "backupsCard" in js
    from app.features import IDS

    assert not any("backup" in key for key in IDS)


def test_hooks_do_not_touch_the_app_version_or_other_files(tmp_path):
    data = tmp_path / "data"
    (data / "files").mkdir(parents=True)
    (data / "files" / "photo.jpg").write_bytes(b"photo")
    _make_db(data).close()
    assert _hook(data, "pre").returncode == 0
    assert (data / "files" / "photo.jpg").read_bytes() == b"photo"


# --- 1.9.1: startup, shutdown and periodic copies ---------------------------------

def _stamp(data: Path) -> dict:
    return json.loads((data / "ha-backup" / "last-captured.json").read_text())


def test_startup_writes_a_copy_and_records_the_source(client):
    http, data = client
    assert ha_backup.snapshot_path(data).is_file()
    assert _stamp(data)["source"] == "startup"
    assert http.get("/api/backups/status").json()["last_capture_source"] == "startup"


def test_graceful_shutdown_writes_a_copy_with_the_latest_data(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app

    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("MQTT_ENABLED", "false")
    monkeypatch.setenv("RECALL_WATCH", "false")
    with TestClient(create_app()) as http:
        http.post("/api/firearms", json={"make": "Ruger", "model": "LCP", "serial": "SN-SHUT-1"})
        assert _stamp(data)["source"] == "startup"
    assert _stamp(data)["source"] == "shutdown"  # leaving the client runs the lifespan shutdown
    snap = sqlite3.connect(ha_backup.snapshot_path(data))
    assert snap.execute("SELECT serial FROM firearms").fetchall() == [("SN-SHUT-1",)]
    snap.close()


def test_periodic_refresh_only_when_the_database_changed(client):
    http, data = client
    assert ha_backup.refresh(data, "periodic", only_if_changed=True) is False  # nothing changed since startup
    http.post("/api/firearms", json={"make": "Glock", "model": "19"})
    assert ha_backup.refresh(data, "periodic", only_if_changed=True) is True
    assert _stamp(data)["source"] == "periodic"
    assert ha_backup.refresh(data, "periodic", only_if_changed=True) is False


def test_periodic_timer_runs_and_stops(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _make_db(data).close()
    timer = ha_backup.PeriodicSnapshot(data, interval=0.05)
    timer.start()
    deadline = time.time() + 3
    while not ha_backup.snapshot_path(data).is_file() and time.time() < deadline:
        time.sleep(0.02)
    timer.stop()
    assert ha_backup.snapshot_path(data).is_file()
    assert _stamp(data)["source"] == "periodic"


def test_stopped_addon_backup_still_has_the_database(tmp_path, monkeypatch):
    """Start, change data, stop: the copy left behind holds the latest data, and it is what the backup takes."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("MQTT_ENABLED", "false")
    monkeypatch.setenv("RECALL_WATCH", "false")
    with TestClient(create_app()) as http:
        http.post("/api/firearms", json={"make": "Ruger", "model": "LCP", "serial": "SN-STOP-1"})
    # The add-on is stopped, so no pre hook runs. Simulate the backup by taking what is not excluded.
    config = (ROOT / "config.yaml").read_text(encoding="utf-8")
    assert '"range_assistant.db"' in config
    snap = sqlite3.connect(ha_backup.snapshot_path(data))
    assert snap.execute("SELECT serial FROM firearms").fetchall() == [("SN-STOP-1",)]
    assert snap.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    snap.close()


def test_restore_prefers_the_snapshot_when_live_is_missing_or_corrupt(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    conn = _make_db(data)
    conn.execute("UPDATE counter SET n = 7 WHERE id = 1")
    conn.close()
    assert ha_backup.pre(data) == 0
    live = data / "range_assistant.db"

    # missing
    for suffix in ("", "-wal", "-shm"):
        Path(str(live) + suffix).unlink(missing_ok=True)
    assert ha_backup.recover_on_start(data) == "missing"
    assert _rows(live) == 7

    # corrupt, with no WAL beside it
    for suffix in ("-wal", "-shm"):
        Path(str(live) + suffix).unlink(missing_ok=True)
    live.write_bytes(b"broken" * 500)
    assert ha_backup.recover_on_start(data) == "damaged"
    assert _rows(live) == 7
    assert list((data / "backups").glob("damaged-*.db"))

    # healthy live database is kept even if it differs from the copy
    conn = connect(live)
    conn.execute("UPDATE counter SET n = 9 WHERE id = 1")
    conn.close()
    for suffix in ("-wal", "-shm"):
        Path(str(live) + suffix).unlink(missing_ok=True)
    assert ha_backup.recover_on_start(data) is None
    assert _rows(live) == 9


def test_a_broken_snapshot_is_never_used_for_recovery(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    ha_backup.snapshot_dir(data).mkdir()
    ha_backup.snapshot_path(data).write_bytes(b"junk")
    assert ha_backup.recover_on_start(data) is None
    assert not (data / "range_assistant.db").exists()


def test_refresh_never_raises(tmp_path):
    assert ha_backup.refresh(tmp_path / "does-not-exist", "startup") is False
    data = tmp_path / "data"
    data.mkdir()
    (data / "range_assistant.db").write_bytes(b"nope" * 100)
    assert ha_backup.refresh(data, "shutdown") is False
