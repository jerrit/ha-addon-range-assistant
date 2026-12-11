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


def pre(data_dir: Path) -> int:
    """Write the consistent copy. Returns a process exit code; 0 means the backup may go ahead."""
    data_dir = Path(data_dir)
    live = data_dir / "range_assistant.db"
    folder = snapshot_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = snapshot_path(data_dir)
    partial = folder / (SNAPSHOT_DB + ".partial")
    partial.unlink(missing_ok=True)
    captured = _now()
    if live.is_file():
        try:
            source = sqlite3.connect(f"file:{live}?mode=ro", uri=True, timeout=30)
            try:
                out = sqlite3.connect(partial)
                try:
                    source.backup(out)  # consistent even while the app writes
                    out.execute("PRAGMA journal_mode = DELETE")
                finally:
                    out.close()
            finally:
                source.close()
            if not _integrity_ok(partial):
                raise sqlite3.DatabaseError("snapshot failed its integrity check")
            os.replace(partial, target)
        except (sqlite3.Error, OSError) as exc:
            partial.unlink(missing_ok=True)
            if target.is_file() and _integrity_ok(target):
                # Keep the previous good copy rather than lose the database from the backup.
                log.error("Could not refresh the backup copy (%s); the previous copy will be backed up", exc)
                _write_json_atomic(folder / STAMP_FILE, {"captured_at": captured, "stale": True})
                return 0
            log.error("Could not write the backup copy: %s", exc)
            return 1
    for leftover in folder.glob("*.partial"):
        leftover.unlink(missing_ok=True)
    _write_json_atomic(folder / STAMP_FILE, {"captured_at": captured, "stale": False})
    return 0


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
    return {"captured_at": stamp.get("captured_at"), "stale": bool(stamp.get("stale"))}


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
