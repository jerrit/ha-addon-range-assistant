"""Firearms from a spreadsheet: map columns, preview (dry run), then import in one transaction."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.db import backup_connection, transaction, utcnow_iso
from app.errors import AppError, BadInput
from app.repository import _firearm_columns, _record_move, _require_identity

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000

# field -> (label, header synonyms)
FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "make": ("Make", ("make", "manufacturer", "brand", "mfr", "mfg")),
    "model": ("Model", ("model", "model name")),
    "caliber": ("Caliber", ("caliber", "calibre", "cal", "gauge", "chambering", "cartridge")),
    "serial": ("Serial number", ("serial", "serial number", "serial no", "serial #", "s/n", "sn")),
    "firearm_type": ("Type", ("type", "firearm type", "kind", "category", "action")),
    "purchase_date": ("Purchase date", ("purchase date", "purchased", "date purchased", "acquired", "date acquired", "bought")),
    "purchase_price": ("Purchase price", ("purchase price", "price", "paid", "cost", "price paid")),
    "purchased_from": ("Purchased from", ("purchased from", "seller", "dealer", "ffl", "store", "from", "vendor")),
    "current_value": ("Current value", ("current value", "value", "worth", "insured value", "replacement value", "fmv")),
    "location": ("Location", ("location", "storage", "stored", "safe", "where")),
    "prior_rounds": ("Rounds fired before tracking", ("rounds", "round count", "rounds fired", "lifetime rounds", "prior rounds")),
    "cleaning_interval": ("Clean every (rounds)", ("cleaning interval", "clean every")),
    "notes": ("Notes", ("notes", "note", "comments", "comment", "description")),
}

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%m-%d-%Y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9/#]+", " ", str(text or "").lower()).strip()


def decode(raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise BadInput("That file is larger than 2 MB")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise BadInput("Could not read that file as text")


def read_table(text: str) -> tuple[list[str], list[list[str]]]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [row for row in csv.reader(io.StringIO(text), dialect) if any(cell.strip() for cell in row)]
    if not rows:
        raise BadInput("That file has no rows")
    headers = [cell.strip() for cell in rows[0]]
    body = rows[1:]
    if len(body) > MAX_ROWS:
        raise BadInput(f"Up to {MAX_ROWS} rows at a time")
    return headers, body


def suggest_mapping(headers: list[str]) -> dict[str, str | None]:
    """field -> header. Exact synonym matches first, then 'contains'."""
    mapping: dict[str, str | None] = {field: None for field in FIELDS}
    used: set[str] = set()
    normalized = [(_norm(h), h) for h in headers]
    for exact in (True, False):
        for field, (_label, words) in FIELDS.items():
            if mapping[field]:
                continue
            for norm, header in normalized:
                if header in used or not norm:
                    continue
                hit = norm in words if exact else any(re.search(rf"\b{re.escape(w)}\b", norm) for w in words if len(w) > 3)
                if hit:
                    mapping[field] = header
                    used.add(header)
                    break
    return mapping


def _date(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    raise BadInput(f"Purchase date '{value}' is not a date I can read (try 2023-04-12 or 4/12/2023)")


def _number(value: str) -> str:
    cleaned = value.strip().replace("$", "").replace(",", "").replace("USD", "").strip()
    return cleaned


def _whole(value: str) -> str:
    cleaned = value.strip().replace(",", "").lstrip("~").strip()
    return cleaned


def plan(conn: sqlite3.Connection, raw: bytes, mapping: dict | None) -> dict:
    headers, body = read_table(decode(raw))
    suggested = suggest_mapping(headers)
    if mapping is None:
        mapping = suggested
    clean_map: dict[str, str | None] = {}
    for field in FIELDS:
        header = mapping.get(field)
        if header in (None, ""):
            clean_map[field] = None
        elif header not in headers:
            raise BadInput(f"Column '{header}' is not in the file")
        else:
            clean_map[field] = header
    if not any(clean_map[f] for f in ("make", "model")):
        raise BadInput("Map a column to Make or Model")
    index = {header: i for i, header in enumerate(headers)}

    existing = {
        str(row[0]).strip().casefold(): row[1]
        for row in conn.execute("SELECT serial, TRIM(make || ' ' || model) FROM firearms WHERE serial IS NOT NULL AND TRIM(serial) != ''")
    }
    locations = {str(row[1]).strip().casefold(): row[0] for row in conn.execute("SELECT id, name FROM locations")}
    seen: dict[str, int] = {}
    new_locations: list[str] = []
    results = []
    for offset, cells in enumerate(body):
        line = offset + 2
        values = {field: (cells[index[h]].strip() if h is not None and index[h] < len(cells) else "") for field, h in clean_map.items()}
        label = " ".join(part for part in (values["make"], values["model"]) if part) or f"Row {line}"
        entry = {"line": line, "label": label, "status": "create", "messages": [], "values": values}
        results.append(entry)
        serial_key = values["serial"].casefold()
        if serial_key and serial_key in existing:
            entry["status"] = "skip"
            entry["messages"].append(f"Already in your collection ({existing[serial_key]}) with this serial")
            continue
        if serial_key and serial_key in seen:
            entry["status"] = "skip"
            entry["messages"].append(f"Same serial as row {seen[serial_key]}")
            continue
        try:
            payload = {
                key: values[key]
                for key in ("make", "model", "caliber", "serial", "firearm_type", "purchased_from", "notes")
            }
            payload["purchase_date"] = _date(values["purchase_date"])
            payload["purchase_price"] = _number(values["purchase_price"])
            payload["current_value"] = _number(values["current_value"])
            payload["prior_rounds"] = _whole(values["prior_rounds"])
            payload["cleaning_interval"] = _whole(values["cleaning_interval"])
            columns = _firearm_columns(conn, payload, partial=False)
            _require_identity(columns["make"], columns["model"])
        except AppError as exc:
            entry["status"] = "error"
            entry["messages"].append(str(exc))
            continue
        if columns["prior_rounds"]:
            columns["prior_rounds_estimated"] = 1
        location = values["location"]
        if location:
            key = location.casefold()
            if key not in locations and location not in new_locations and key not in {n.casefold() for n in new_locations}:
                new_locations.append(location)
            if key not in locations:
                entry["messages"].append(f"New location: {location}")
        entry["_columns"] = columns
        if serial_key:
            seen[serial_key] = line
    counts = {status: sum(1 for r in results if r["status"] == status) for status in ("create", "skip", "error")}
    return {
        "headers": headers,
        "fields": [{"key": key, "label": label} for key, (label, _w) in FIELDS.items()],
        "suggested": suggested,
        "mapping": clean_map,
        "rows": results,
        "counts": counts,
        "new_locations": new_locations,
    }


def public(result: dict) -> dict:
    out = dict(result)
    out["rows"] = [{k: v for k, v in row.items() if not k.startswith("_")} for row in result["rows"]]
    return out


def apply(conn: sqlite3.Connection, result: dict, backup_dir: Path, today: str) -> dict:
    """Insert every 'create' row in one transaction, after a database copy."""
    to_create = [row for row in result["rows"] if row["status"] == "create"]
    if not to_create:
        raise BadInput("Nothing to import: every row was skipped or had a problem")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_name = f"pre-csv-import-{stamp}.db"
    backup_connection(conn, backup_dir / backup_name)
    created: list[int] = []
    with transaction(conn):
        location_ids = {str(row[1]).strip().casefold(): row[0] for row in conn.execute("SELECT id, name FROM locations")}
        for name in result["new_locations"]:
            sort = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM locations").fetchone()[0]
            cursor = conn.execute(
                "INSERT INTO locations (name, sort_order, created_at, kind) VALUES (?, ?, ?, 'other')",
                (name[:100], sort, utcnow_iso()),
            )
            location_ids[name.casefold()] = int(cursor.lastrowid)
        for row in to_create:
            columns = dict(row["_columns"])
            location = row["values"]["location"]
            columns["location_id"] = location_ids.get(location.casefold()) if location else None
            now = utcnow_iso()
            columns["created_at"] = now
            columns["updated_at"] = now
            keys = list(columns)
            cursor = conn.execute(
                f"INSERT INTO firearms ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
                [columns[key] for key in keys],
            )
            firearm_id = int(cursor.lastrowid)
            created.append(firearm_id)
            if columns["location_id"] is not None:
                _record_move(conn, firearm_id, None, columns["location_id"], today, "Imported from CSV")
    return {"created": len(created), "firearm_ids": created, "locations_created": len(result["new_locations"]), "backup": backup_name}
