"""Full backup zip and restore.

The zip is the portable copy: manifest.json, data.json, and files/.
Restore replaces the live database and photo files. The previous database
is copied into /data/backups first, and a failed restore leaves the live
data where it was.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from app.db import backup_connection, connect, migrate, prune_backups
from app.errors import BadInput, Conflict
from app.lock import data_lock
from app.mags import MAG_BASEPLATES, MAG_STYLES
from app.photos import SAFE_FILENAME, _write_thumb, open_image
from app.repository import (
    ADDED_COLUMNS,
    ADDED_TABLES,
    IMPORT_ORDER,
    LOCATION_KINDS,
    STATUSES,
    TABLES,
    dump_all,
    load_dump,
)
from app.settings import Settings

log = logging.getLogger(__name__)

MAX_MEMBER = 30 * 1024 * 1024
MAX_TOTAL = 2 * 1024 * 1024 * 1024
_OWNERS = {
    "firearm": "firearms",
    "serial": "firearm_serials",
    "range_day": "range_days",
    "license": "licenses",
    "note": "firearm_notes",
    "wish": "wishlist",
}
_KINDS = {
    "firearm": {"gallery", "serial", "receipt", "document"},
    "serial": {"serial"},
    "range_day": {"target"},
    "license": {"front", "back"},
    "note": {"note"},
    "wish": {"gallery"},
}


def _write_fsync(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _optional_int(value, label: str) -> None:
    if value is None or _is_int(value):
        return
    raise BadInput(label)


def prepare_dump(data: dict) -> dict:
    """Bring older backups up to the current format.

    Fills timestamps on backups written before range days stored a clock
    time, and gives tables or columns added in later versions an empty or
    default value so an older zip still restores.
    """
    if not isinstance(data, dict):
        return data
    for table in ADDED_TABLES:
        if table not in data:
            data[table] = []
    for table, defaults in ADDED_COLUMNS.items():
        for row in data.get(table) or []:
            if isinstance(row, dict):
                for column, value in defaults.items():
                    row.setdefault(column, value)
    for row in data.get("range_days") or []:
        if not isinstance(row, dict):
            continue
        if not row.get("shot_at"):
            day = str(row.get("shot_date") or "")
            row["shot_at"] = f"{day}T00:00:00" if len(day) == 10 else row.get("shot_at")
            row["time_explicit"] = 0
        if row.get("time_explicit") is None:
            row["time_explicit"] = 0
        if isinstance(row.get("time_explicit"), bool):
            row["time_explicit"] = int(row["time_explicit"])
    for row in data.get("cleanings") or []:
        if not isinstance(row, dict):
            continue
        cleaned = row.get("cleaned_at") or ""
        if isinstance(cleaned, str) and len(cleaned) == 10:
            row["cleaned_at"] = f"{cleaned}T00:00:00"
            row["time_explicit"] = 0
        elif row.get("time_explicit") is None:
            row["time_explicit"] = 1
        if isinstance(row.get("time_explicit"), bool):
            row["time_explicit"] = int(row["time_explicit"])
    return data


def _check_link(url) -> None:
    if not isinstance(url, str) or urlsplit(url).scheme.lower() not in ("http", "https"):
        raise BadInput("A saved link is not a web address")


def validate_backup(manifest: dict, data: dict, files: dict[str, bytes]) -> None:
    if not isinstance(manifest, dict) or manifest.get("app") != "range_assistant" or manifest.get("format") != 1:
        raise BadInput("That file is not a Range Assistant backup")
    if not isinstance(data, dict):
        raise BadInput("Backup data is missing")

    ids: dict[str, set[int]] = {}
    for table, columns in TABLES.items():
        rows = data.get(table)
        if not isinstance(rows, list):
            raise BadInput(f"Backup is missing {table}")
        seen: set[int] = set()
        for row in rows:
            if not isinstance(row, dict) or any(column not in row for column in columns):
                raise BadInput(f"Backup {table} is incomplete")
            if not _is_int(row["id"]) or row["id"] < 1:
                raise BadInput(f"Backup {table} has a bad id")
            if row["id"] in seen:
                raise BadInput(f"Backup {table} repeats an id")
            seen.add(row["id"])
        ids[table] = seen

    for row in data["firearms"]:
        _optional_int(row["location_id"], "A firearm points at a missing location")
        if row["location_id"] is not None and row["location_id"] not in ids["locations"]:
            raise BadInput("A firearm points at a missing location")
        _optional_int(row["purchase_price_cents"], "A purchase price is invalid")
        _optional_int(row["current_value_cents"], "A current value is invalid")
        _optional_int(row["cleaning_interval"], "A cleaning interval is invalid")
        if not isinstance(row["serial"], str):
            raise BadInput("A serial number is invalid")
    for row in data["firearm_serials"]:
        if row["firearm_id"] not in ids["firearms"]:
            raise BadInput("An extra serial points at a missing firearm")
        if not isinstance(row["serial"], str) or not isinstance(row["label"], str):
            raise BadInput("An extra serial is invalid")
    day_ids = ids["range_days"]
    seen_pairs: set[tuple[int, int]] = set()
    for row in data["range_day_firearms"]:
        if row["range_day_id"] not in day_ids or row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A range day points at a missing firearm")
        if not _is_int(row["rounds"]) or row["rounds"] < 0:
            raise BadInput("A round count is invalid")
        pair = (row["range_day_id"], row["firearm_id"])
        if pair in seen_pairs:
            raise BadInput("A range day lists the same firearm twice")
        seen_pairs.add(pair)
    for row in data["cleanings"]:
        if row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A cleaning points at a missing firearm")
    for row in data["firearms"]:
        if row.get("is_loaner", 0) not in (0, 1, False, True) or not isinstance(row.get("owner_name", ""), str):
            raise BadInput("A borrowed-gun flag or owner name is invalid")
    for row in data["firearms"]:
        if row["status"] not in STATUSES:
            raise BadInput("A firearm status is invalid")
    for row in data["firearm_status_history"]:
        if row["firearm_id"] not in ids["firearms"] or row["status"] not in STATUSES:
            raise BadInput("Status history points at a missing firearm")
        _optional_int(row["price_cents"], "A sale price is invalid")
    for row in data["accessories"]:
        _optional_int(row["firearm_id"], "An accessory points at a missing firearm")
        if row["firearm_id"] is not None and row["firearm_id"] not in ids["firearms"]:
            raise BadInput("An accessory points at a missing firearm")
        _optional_int(row["current_value_cents"], "An accessory value is invalid")
        _optional_int(row["purchase_price_cents"], "An accessory price is invalid")
        if not _is_int(row["quantity"]) or row["quantity"] < 1:
            raise BadInput("An accessory quantity is invalid")
    for row in data["accessory_moves"]:
        if row["accessory_id"] not in ids["accessories"]:
            raise BadInput("Accessory history points at a missing accessory")
    for row in data["locations"]:
        if row["kind"] not in LOCATION_KINDS:
            raise BadInput("A location kind is invalid")
        if row["parent_location_id"] is not None and row["parent_location_id"] not in ids["locations"]:
            raise BadInput("A location sits inside a missing location")
    for table in ("locations", "firearms", "wishlist"):
        for row in data[table]:
            if not isinstance(row["tracker_name"], str) or row["tracker_type"] not in ("", "airtag", "tile", "other"):
                raise BadInput("A tracker is invalid")
    for row in data["accessories"]:
        if row["battery_type"] not in ("", "CR2032", "CR123A", "18650", "AA", "AAA", "Other"):
            raise BadInput("An accessory battery type is invalid")
        _optional_int(row["battery_interval_months"], "A battery interval is invalid")
        if row["battery_changed_on"] is not None and not isinstance(row["battery_changed_on"], str):
            raise BadInput("A battery date is invalid")
    for row in data["battery_changes"]:
        if row["accessory_id"] not in ids["accessories"] or not isinstance(row["changed_on"], str):
            raise BadInput("A battery history entry is invalid")
    seen_hits: set[tuple[int, str]] = set()
    for row in data["recall_hits"]:
        if row["firearm_id"] not in ids["firearms"] or row["status"] not in ("new", "dismissed", "not_mine"):
            raise BadInput("A recall item is invalid")
        _check_link(row["url"])
        pair = (row["firearm_id"], row["fingerprint"])
        if pair in seen_hits:
            raise BadInput("A recall item is repeated")
        seen_hits.add(pair)
    for row in data["round_adjustments"]:
        if row["firearm_id"] not in ids["firearms"] or not _is_int(row["rounds"]):
            raise BadInput("A round adjustment is invalid")
    for row in data["firearm_notes"]:

        if row["firearm_id"] not in ids["firearms"] or not isinstance(row["body"], str):
            raise BadInput("A firearm note is invalid")
    for row in data["parts"]:
        if row["firearm_id"] not in ids["firearms"] or not isinstance(row["name"], str):
            raise BadInput("A part is invalid")
    for row in data["part_installs"]:
        if row["part_id"] not in ids["parts"] or not _is_int(row["installed_at_rounds"]) or row["installed_at_rounds"] < 0:
            raise BadInput("A part history entry is invalid")
    for row in data["magazines"]:
        if row["firearm_id"] not in ids["firearms"] or not _is_int(row["capacity"]) or row["capacity"] < 1:
            raise BadInput("A magazine is invalid")
        if row.get("style", "auto") not in MAG_STYLES or row.get("baseplate", "auto") not in MAG_BASEPLATES:
            raise BadInput("A magazine style is invalid")
    for row in data["range_plans"]:
        if not isinstance(row["plan_date"], str) or len(row["plan_date"]) != 10:
            raise BadInput("A range plan has an invalid date")
        _optional_int(row["range_day_id"], "A range plan points at a missing range day")
        if row["range_day_id"] is not None and row["range_day_id"] not in ids["range_days"]:
            raise BadInput("A range plan points at a missing range day")
    seen_plan_guns: set[tuple[int, int]] = set()
    for row in data["range_plan_guns"]:
        pair = (row["plan_id"], row["firearm_id"])
        if row["plan_id"] not in ids["range_plans"] or row["firearm_id"] not in ids["firearms"] or pair in seen_plan_guns:
            raise BadInput("A range plan firearm is invalid")
        seen_plan_guns.add(pair)
    for row in data["range_plan_todos"]:
        if row["plan_id"] not in ids["range_plans"] or row["kind"] not in ("drill", "tip", "todo") or not isinstance(row["title"], str) or row["done"] not in (0, 1):
            raise BadInput("A range plan to-do is invalid")
    for row in data["range_plan_checks"]:
        if row["plan_id"] not in ids["range_plans"] or row["kind"] not in ("default", "gun", "mags", "custom") or not isinstance(row["label"], str) or row["checked"] not in (0, 1):
            raise BadInput("A range plan checklist item is invalid")
        if row["firearm_id"] is not None and row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A range plan checklist item points at a missing firearm")
    for row in data["range_sessions"]:
        if row.get("plan_id") is not None and row["plan_id"] not in ids["range_plans"]:
            raise BadInput("A range session points at a missing range plan")
        if row["status"] not in ("active", "ended"):
            raise BadInput("A range session status is invalid")
        if row["range_day_id"] is not None and row["range_day_id"] not in ids["range_days"]:
            raise BadInput("A range session points at a missing range day")
    for row in data["range_session_guns"]:
        if row["session_id"] not in ids["range_sessions"] or row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A range session firearm is invalid")
        if row["ammo_id"] is not None and row["ammo_id"] not in ids["ammo"]:
            raise BadInput("A range session points at missing ammo")
    for row in data["range_session_taps"]:
        if row["session_id"] not in ids["range_sessions"] or row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A range session tap is invalid")
        if row["kind"] not in ("rounds", "malfunction") or not _is_int(row["delta"]):
            raise BadInput("A range session tap is invalid")
    seen_events: set[str] = set()
    for row in data["range_session_events"]:
        client_id = row.get("client_id")
        if row.get("session_id") not in ids["range_sessions"] or not isinstance(client_id, str) or not client_id or client_id in seen_events:
            raise BadInput("A range session event is invalid")
        if row.get("kind") not in ("tap", "undo", "end"):
            raise BadInput("A range session event is invalid")
        seen_events.add(client_id)
    for row in data["malfunctions"]:
        if row["range_day_id"] not in ids["range_days"] or row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A malfunction points at a missing range day or firearm")
    if len([row for row in data["range_sessions"] if row["status"] == "active"]) > 1:
        raise BadInput("A backup can hold only one active range session")
    for row in data["ammo"]:
        _optional_int(row["location_id"], "Ammo points at a missing location")
        if row["location_id"] is not None and row["location_id"] not in ids["locations"]:
            raise BadInput("Ammo points at a missing location")
        _optional_int(row["cost_per_round_cents"], "An ammo cost is invalid")
        _optional_int(row["low_stock_threshold"], "An ammo threshold is invalid")
    for row in data["ammo_adjustments"]:
        if row["ammo_id"] not in ids["ammo"]:
            raise BadInput("An ammo adjustment points at missing ammo")
        if not _is_int(row["delta"]):
            raise BadInput("An ammo adjustment is invalid")
    for row in data["range_day_firearms"]:
        _optional_int(row["ammo_id"], "A range day points at missing ammo")
        if row["ammo_id"] is not None and row["ammo_id"] not in ids["ammo"]:
            raise BadInput("A range day points at missing ammo")
    for row in data["licenses"]:
        _optional_int(row["firearm_id"], "A license points at a missing firearm")
        if row["firearm_id"] is not None and row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A license points at a missing firearm")
        if not isinstance(row["license_number"], str):
            raise BadInput("A license number is invalid")
    for row in data["location_history"]:
        if row["firearm_id"] not in ids["firearms"]:
            raise BadInput("Location history points at a missing firearm")
    for row in data["wishlist"]:
        if not isinstance(row["name"], str) or not row["name"]:
            raise BadInput("A wish list item has no name")
        if row["kind"] not in ("gun", "optic", "accessory", "ammo", "other"):
            raise BadInput("A wish list item has an unknown type")
        if row["priority"] not in ("must", "want", "someday"):
            raise BadInput("A wish list item has an unknown priority")
        if row["status"] not in ("wanted", "acquired"):
            raise BadInput("A wish list item has an unknown status")
        _optional_int(row["target_price_cents"], "A wish list target price is invalid")
        _optional_int(row["seen_price_cents"], "A wish list seen price is invalid")
    for row in data["wishlist_links"]:
        if row["wish_id"] not in ids["wishlist"]:
            raise BadInput("A wish list link points at a missing item")
        _check_link(row["url"])
        if row["price_status"] not in ("", "ok", "not_found", "no_price", "blocked", "down"):
            raise BadInput("A wish list link has an unknown price status")
        for key in ("price_cents", "low_cents", "in_stock"):
            _optional_int(row[key], "A wish list price is invalid")
    link_ids = {row["id"] for row in data["wishlist_links"]}
    for table in ("price_history", "price_alerts"):
        for row in data[table]:
            if row["link_id"] not in link_ids:
                raise BadInput("A price entry points at a missing link")
            _optional_int(row["price_cents"], "A price entry is invalid")
    for row in data["drills"]:
        if not isinstance(row["name"], str) or not row["name"].strip() or row["best_by"] not in ("time", "score", "hit_factor"):
            raise BadInput("A drill is invalid")
        for key in ("shots", "par_ms", "max_score"):
            _optional_int(row[key], "A drill is invalid")
    for row in data["drill_runs"]:
        if not isinstance(row["drill_name"], str) or not isinstance(row["drill_key"], str) or row["best_by"] not in ("time", "score", "hit_factor"):
            raise BadInput("A drill run is invalid")
        for key, table in (("drill_id", "drills"), ("firearm_id", "firearms"), ("range_day_id", "range_days"), ("session_id", "range_sessions")):
            _optional_int(row[key], "A drill run points at something missing")
            if row[key] is not None and row[key] not in ids[table]:
                raise BadInput("A drill run points at something missing")
        for key in ("time_ms", "score", "max_score", "par_ms"):
            _optional_int(row[key], "A drill run is invalid")
        if row["client_id"] is not None and not isinstance(row["client_id"], str):
            raise BadInput("A drill run is invalid")
        try:
            shots = json.loads(row["shots_ms"]) if isinstance(row["shots_ms"], str) else None
        except ValueError:
            shots = None
        if not isinstance(shots, list) or not all(_is_int(value) for value in shots):
            raise BadInput("A drill run has invalid shot times")
    run_clients = [row["client_id"] for row in data["drill_runs"] if row["client_id"] is not None]
    if len(run_clients) != len(set(run_clients)):
        raise BadInput("Two drill runs share an id")
    for row in data["firearm_guides"]:
        if row["firearm_id"] not in ids["firearms"]:
            raise BadInput("A cleaning guide points at a missing firearm")
        _check_link(row["url"])
    for row in data["photos"]:
        owner = row["owner_type"]
        if owner not in _OWNERS or row["kind"] not in _KINDS[owner]:
            raise BadInput("A photo record is invalid")
        if row["owner_id"] not in ids[_OWNERS[owner]]:
            raise BadInput("A photo points at a missing record")
        filename = row["filename"]
        if not isinstance(filename, str) or not SAFE_FILENAME.match(filename):
            raise BadInput("Backup contains an unsafe file name")
        if filename not in files:
            raise BadInput(f"Backup is missing the file {filename}")


def _read_zip(path: Path) -> tuple[dict, dict, dict[str, bytes]]:
    if not zipfile.is_zipfile(path):
        raise BadInput("That file is not a zip backup")
    files: dict[str, bytes] = {}
    manifest = None
    data = None
    total = 0
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            total += info.file_size
            if total > MAX_TOTAL or info.file_size > MAX_MEMBER:
                raise BadInput("That backup is too large")
            name = info.filename.replace("\\", "/")
            if name in {"manifest.json", "data.json"}:
                raw = archive.read(info)
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise BadInput("Backup metadata is unreadable") from exc
                if name == "manifest.json":
                    manifest = parsed
                else:
                    data = parsed
                continue
            if name.startswith("files/") and name.count("/") == 1:
                filename = name.split("/", 1)[1]
                if not SAFE_FILENAME.match(filename):
                    raise BadInput("Backup contains an unsafe file name")
                files[filename] = archive.read(info)
    if not isinstance(manifest, dict) or not isinstance(data, dict):
        raise BadInput("Backup metadata is missing")
    return manifest, data, files


def export_zip(settings: Settings) -> Path:
    with data_lock:
        settings.ensure_dirs()
        conn = connect(settings.db_path)
        try:
            payload = dump_all(conn)
        finally:
            conn.close()
        missing = [
            photo["filename"]
            for photo in payload["photos"]
            if not (settings.files_dir / photo["filename"]).is_file()
        ]
        if missing:
            raise Conflict(
                "Backup stopped because photo files are missing: " + ", ".join(missing)
            )
        dest = settings.data_dir / "tmp" / f"export-{uuid.uuid4().hex}.zip"
        manifest = {
            "app": "range_assistant",
            "format": 1,
            "exported_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        }
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            archive.writestr("data.json", json.dumps(payload, indent=2))
            for photo in payload["photos"]:
                archive.write(settings.files_dir / photo["filename"], f"files/{photo['filename']}")
        log.info(
            "Exported %s firearms and %s files",
            len(payload["firearms"]),
            len(payload["photos"]),
        )
        return dest


def _restore_thumbs(settings: Settings) -> None:
    if settings.thumbs_dir.exists():
        for old in settings.thumbs_dir.glob("*"):
            if old.is_file():
                old.unlink()
    if not settings.files_dir.exists():
        return
    for path in settings.files_dir.iterdir():
        if not path.is_file():
            continue
        image = open_image(path.read_bytes())
        if image is not None:
            _write_thumb(settings, image, path.name)


def import_zip(settings: Settings, source: Path) -> dict:
    manifest, data, files = _read_zip(source)
    prepare_dump(data)
    validate_backup(manifest, data, files)
    with data_lock:
        settings.ensure_dirs()
        work = settings.data_dir / "tmp" / f"restore-{uuid.uuid4().hex}"
        work.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        safety_db = settings.backup_dir / f"pre-import-{stamp}.db"
        hold = settings.data_dir / f".files-prev-{stamp}"
        swapped_db = False
        finished = False
        try:
            new_db = work / "restore.db"
            conn = connect(new_db)
            try:
                migrate(conn, work / "migration-backups")
                load_dump(conn, data)
                integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise BadInput("Restored database failed its integrity check")
                if conn.execute("PRAGMA foreign_key_check").fetchall():
                    raise BadInput("Restored database has a broken link between records")
            finally:
                conn.close()

            new_files = work / "files"
            new_files.mkdir()
            for name, blob in files.items():
                _write_fsync(new_files / name, blob)

            if settings.db_path.exists():
                live = connect(settings.db_path)
                try:
                    live.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    backup_connection(live, safety_db)
                finally:
                    live.close()
            if settings.files_dir.exists() and any(settings.files_dir.iterdir()):
                safety_files = settings.backup_dir / f"pre-import-{stamp}-files"
                counter = 2
                while safety_files.exists():  # two restores within one second must not collide
                    safety_files = settings.backup_dir / f"pre-import-{stamp}-files-{counter}"
                    counter += 1
                shutil.copytree(settings.files_dir, safety_files)

            if settings.files_dir.exists():
                settings.files_dir.rename(hold)
            new_files.rename(settings.files_dir)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(settings.db_path) + suffix)
                if sidecar.exists():
                    sidecar.unlink()
            os.replace(new_db, settings.db_path)
            swapped_db = True
            if hold.exists():
                shutil.rmtree(hold, ignore_errors=True)
            try:
                prune_backups(settings.backup_dir)
                _restore_thumbs(settings)
            except Exception:
                log.warning("Thumbnails will be rebuilt on demand")
            finished = True
            counts = {table: len(data.get(table, [])) for table in IMPORT_ORDER}
            log.info("Restored backup with %s firearms", counts["firearms"])
            return counts
        except Exception:
            if finished:
                raise
            if settings.files_dir.exists() and hold.exists() and not swapped_db:
                shutil.rmtree(settings.files_dir, ignore_errors=True)
                hold.rename(settings.files_dir)
            elif not settings.files_dir.exists() and hold.exists():
                hold.rename(settings.files_dir)
            if swapped_db and safety_db.exists():
                for suffix in ("-wal", "-shm"):
                    sidecar = Path(str(settings.db_path) + suffix)
                    if sidecar.exists():
                        sidecar.unlink()
                shutil.copyfile(safety_db, settings.db_path)
            raise
        finally:
            shutil.rmtree(work, ignore_errors=True)


def counts_from_db(conn: sqlite3.Connection) -> dict:
    return {
        table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        for table in TABLES
    }
