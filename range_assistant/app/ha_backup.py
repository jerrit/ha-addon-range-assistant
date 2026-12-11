"""Home Assistant backup hooks.

Home Assistant backs the add-on up while it runs (``backup: hot``). A live SQLite
database in WAL mode is several files (the database, ``-wal`` and ``-shm``) that a
backup copies one after another, so the copies can disagree. The pre hook therefore
writes one consistent copy of the database with SQLite's online backup API to
``/data/ha-backup/snapshot.sqlite3`` before the backup is taken, and notes the time
in ``/data/ha-backup/last-captured.json``. ``backup_exclude`` leaves the live database
files out of Home Assistant backups, so a backup holds exactly one database: the copy.

The copy is kept, not deleted by the post hook, because a backup can still be running
when the post hook is called. At the next start the copy is used only when the live
database is missing (a restore from a Home Assistant backup) or fails its integrity
check; otherwise it is simply replaced by the next backup.

Usage inside the container: ``python -m app.ha_backup pre`` / ``python -m app.ha_backup post``.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

SNAPSHOT_DIR = "ha-backup"
SNAPSHOT_DB = "snapshot.sqlite3"
STAMP_FILE = "last-captured.json"
EXPORT_KEY = "last_export_at"


def snapshot_dir(data_dir: Path) -> Path:
    return Path(data_dir) / SNAPSHOT_DIR


def snapshot_path(data_dir: Path) -> Path:
    return snapshot_dir(data_dir) / SNAPSHOT_DB


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _integrity_ok(path: Path) -> bool:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
        try:
            return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _write_json_atomic(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return {}


SOURCES = ("pre-hook", "startup", "shutdown", "periodic")
PERIOD_SECONDS = 6 * 3600
_snapshot_lock = __import__("threading").Lock()


def pre(data_dir: Path, source: str = "pre-hook") -> int:
    """Write the consistent copy. Returns a process exit code; 0 means the backup may go ahead."""
    with _snapshot_lock:
        return _pre(Path(data_dir), source)


def _pre(data_dir: Path, source: str) -> int:
    live = data_dir / "range_assistant.db"
    folder = snapshot_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = snapshot_path(data_dir)
    partial = folder / (SNAPSHOT_DB + ".partial")
    partial.unlink(missing_ok=True)
    captured = _now()
    if live.is_file():
        try:
            src_conn = sqlite3.connect(f"file:{live}?mode=ro", uri=True, timeout=30)
            try:
                out = sqlite3.connect(partial)
                try:
                    src_conn.backup(out)  # consistent even while the app writes
                    out.execute("PRAGMA journal_mode = DELETE")
                finally:
                    out.close()
            finally:
                src_conn.close()
            if not _integrity_ok(partial):
                raise sqlite3.DatabaseError("snapshot failed its integrity check")
            os.replace(partial, target)
        except (sqlite3.Error, OSError) as exc:
            partial.unlink(missing_ok=True)
            if target.is_file() and _integrity_ok(target):
                # Keep the previous good copy rather than lose the database from the backup.
                log.error("Could not refresh the backup copy (%s); the previous copy will be backed up", exc)
                _write_json_atomic(folder / STAMP_FILE, {"captured_at": captured, "stale": True, "source": source})
                return 0
            log.error("Could not write the backup copy: %s", exc)
            return 1
    for leftover in folder.glob("*.partial"):
        leftover.unlink(missing_ok=True)
    _write_json_atomic(folder / STAMP_FILE, {"captured_at": captured, "stale": False, "source": source})
    return 0


def _state_file(data_dir: Path) -> Path:
    return snapshot_dir(data_dir) / "db-state.json"


def db_fingerprint(data_dir: Path) -> list:
    """Size and modification time of the database and its WAL: changes whenever the database is written."""
    out = []
    for suffix in ("", "-wal"):
        path = Path(str(Path(data_dir) / "range_assistant.db") + suffix)
        try:
            stat = path.stat()
            out.append([stat.st_size, stat.st_mtime_ns])
        except OSError:
            out.append(None)
    return out


def refresh(data_dir: Path, source: str, only_if_changed: bool = False) -> bool:
    """Take a snapshot outside the backup hook. Never raises. Returns True if a new copy was written."""
    try:
        data_dir = Path(data_dir)
        if not (data_dir / "range_assistant.db").is_file():
            return False
        fingerprint = db_fingerprint(data_dir)
        if only_if_changed and snapshot_path(data_dir).is_file() and _read_json(_state_file(data_dir)).get("fingerprint") == fingerprint:
            return False
        if pre(data_dir, source) != 0:
            return False
        _write_json_atomic(_state_file(data_dir), {"fingerprint": db_fingerprint(data_dir)})
        return True
    except Exception:
        log.exception("Could not refresh the backup copy (%s)", source)
        return False


class PeriodicSnapshot:
    """Refreshes the copy every few hours while the add-on runs, but only when the database changed."""

    def __init__(self, data_dir: Path, interval: float = PERIOD_SECONDS):
        import threading

        self.data_dir = Path(data_dir)
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="ha-backup-snapshot", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            refresh(self.data_dir, "periodic", only_if_changed=True)


def post(data_dir: Path) -> int:
    """Nothing is removed: the backup may still be reading the copy. Kept so the hook is explicit."""
    return 0


def recover_on_start(data_dir: Path) -> str | None:
    """Put the backup copy in place when the live database is missing or damaged. Returns what it did."""
    data_dir = Path(data_dir)
    live = data_dir / "range_assistant.db"
    snap = snapshot_path(data_dir)
    if not snap.is_file() or not _integrity_ok(snap):
        return None
    reason = None
    if not live.is_file():
        reason = "missing"
    elif not _sidecars_present(live) and not _integrity_ok(live):
        reason = "damaged"
    if reason is None:
        return None
    if live.is_file():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        (data_dir / "backups").mkdir(parents=True, exist_ok=True)
        try:
            os.replace(live, data_dir / "backups" / f"damaged-{stamp}.db")
        except OSError:
            live.unlink(missing_ok=True)
    tmp = data_dir / "range_assistant.db.recovering"
    tmp.write_bytes(snap.read_bytes())
    os.replace(tmp, live)
    log.warning("Live database was %s; restored it from the Home Assistant backup copy", reason)
    return reason


def _sidecars_present(live: Path) -> bool:
    """A -wal file means the database was in use or not closed cleanly; leave it to SQLite then."""
    wal = Path(str(live) + "-wal")
    return wal.is_file() and wal.stat().st_size > 0


def last_captured(data_dir: Path) -> dict:
    stamp = _read_json(snapshot_dir(data_dir) / STAMP_FILE)
    source = stamp.get("source")
    return {"captured_at": stamp.get("captured_at"), "stale": bool(stamp.get("stale")), "source": source if source in SOURCES else None}


def record_export(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (EXPORT_KEY, _now()),
    )


def status(conn: sqlite3.Connection, data_dir: Path) -> dict:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (EXPORT_KEY,)).fetchone()
    captured = last_captured(data_dir)
    return {
        "included_in_ha_backups": True,
        "last_captured_at": captured["captured_at"],
        "last_capture_stale": captured["stale"],
        "last_capture_source": captured["source"],
        "snapshot_present": snapshot_path(data_dir).is_file(),
        "last_export_at": row[0] if row else None,
    }


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    data_dir = Path(os.environ.get("DATA_DIR") or "/data")
    action = argv[1] if len(argv) > 1 else ""
    try:
        if action == "pre":
            return pre(data_dir)
        if action == "post":
            return post(data_dir)
    except Exception:  # never crash in a way that hides the reason
        log.exception("Backup hook failed")
        return 1
    print("usage: python -m app.ha_backup pre|post", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
