"""One-time cleanup: remove location/camera metadata from photos saved before 1.1.0.

Before any file changes, every original that will change is copied into
/data/backups/location-originals-<time>/ and the copies are checked byte
for byte. Home Assistant backups include that folder. Only then is each
photo replaced, one file at a time, with an atomic rename.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from app.db import connect
from app.errors import BadInput
from app.lock import data_lock
from app.metadata import has_location, strip_metadata
from app.photos import SAFE_FILENAME, open_image
from app.settings import Settings

log = logging.getLogger(__name__)
STATE_FILE = "photo_cleanup.json"


def _photo_files(settings: Settings) -> list[str]:
    conn = connect(settings.db_path)
    try:
        rows = conn.execute(
            "SELECT DISTINCT filename FROM photos WHERE content_type != 'application/pdf' ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    return [row[0] for row in rows if SAFE_FILENAME.match(row[0] or "") and not row[0].endswith(".pdf")]


def _plan(settings: Settings) -> list[tuple[str, bytes, bytes]]:
    plan = []
    for name in _photo_files(settings):
        path = settings.files_dir / name
        if not path.is_file():
            continue
        raw = path.read_bytes()
        image = open_image(raw)
        if image is None:
            continue
        cleaned = strip_metadata(raw, image.format)
        if cleaned != raw:
            plan.append((name, raw, cleaned))
    return plan


def _read_state(settings: Settings) -> dict:
    path = settings.data_dir / STATE_FILE
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def cleanup_status(settings: Settings) -> dict:
    with data_lock:
        plan = _plan(settings)
    return {
        "photos_with_metadata": len(plan),
        "photos_with_location": sum(1 for _, raw, _ in plan if has_location(raw)),
        "last_run": _read_state(settings),
    }


def _fsync_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def strip_existing(settings: Settings, confirm: bool) -> dict:
    if not confirm:
        raise BadInput("Confirm that originals are copied to the backup folder first")
    with data_lock:
        plan = _plan(settings)
        if not plan:
            return {"changed": 0, "backup_folder": None}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        folder = settings.backup_dir / f"location-originals-{stamp}"
        folder.mkdir(parents=True, exist_ok=False)
        manifest = []
        try:
            for name, raw, _cleaned in plan:
                _fsync_write(folder / name, raw)
                if hashlib.sha256((folder / name).read_bytes()).digest() != hashlib.sha256(raw).digest():
                    raise OSError(f"Backup copy of {name} did not verify")
                manifest.append({"file": name, "sha256": hashlib.sha256(raw).hexdigest()})
            _fsync_write(
                folder / "manifest.json",
                json.dumps(
                    {
                        "created_at": stamp,
                        "purpose": "Original photos before location metadata was removed. Copy a file back into /data/files to undo.",
                        "files": manifest,
                    },
                    indent=2,
                ).encode("utf-8"),
            )
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        changed = 0
        for name, _raw, cleaned in plan:
            target = settings.files_dir / name
            temp = settings.files_dir / f".{name}.tmp"
            _fsync_write(temp, cleaned)
            os.replace(temp, target)
            changed += 1
        state = {"ran_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "changed": changed, "backup_folder": f"backups/{folder.name}"}
        _fsync_write(settings.data_dir / STATE_FILE, json.dumps(state).encode("utf-8"))
        log.info("Removed metadata from %s photos; originals in %s", changed, folder)
        return {"changed": changed, "backup_folder": state["backup_folder"]}
