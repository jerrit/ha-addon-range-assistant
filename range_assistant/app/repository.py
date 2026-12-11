"""All collection reads and writes.

Rounds since cleaning are rounds whose range day is strictly after the
latest cleaning. A time entered on either record is used. When neither
record has a time, same-day order follows created_at: rounds logged
before the cleaning do not count, and rounds logged after it do.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from app.db import transaction, utcnow_iso
from app.errors import BadInput, Conflict, NotFound
from app.photos import is_singleton, kinds_for
from app.rounds import display_clock, happened_after, latest_event, local_now_naive
from app.validate import cents_to_dollars, clean_text, dollars_to_cents, parse_clock, parse_date, parse_int

# Column order is the backup format. Import rejects rows that don't match.
TABLES: dict[str, list[str]] = {
    "locations": ["id", "name", "sort_order", "created_at"],
    "firearms": [
        "id",
        "make",
        "model",
        "caliber",
        "serial",
        "firearm_type",
        "purchase_date",
        "purchase_price_cents",
        "purchased_from",
        "current_value_cents",
        "notes",
        "location_id",
        "cleaning_interval",
        "created_at",
        "updated_at",
    ],
    "firearm_serials": ["id", "firearm_id", "label", "serial", "sort_order"],
    "range_days": [
        "id",
        "shot_date",
        "shot_at",
        "time_explicit",
        "location",
        "weather",
        "notes",
        "created_at",
        "updated_at",
    ],
    "range_day_firearms": ["id", "range_day_id", "firearm_id", "rounds"],
    "cleanings": ["id", "firearm_id", "cleaned_at", "time_explicit", "notes", "created_at"],
    "licenses": [
        "id",
        "doc_type",
        "issuing_state",
        "license_number",
        "holder_name",
        "issue_date",
        "expiration_date",
        "notes",
        "firearm_id",
        "created_at",
        "updated_at",
    ],
    "location_history": [
        "id",
        "firearm_id",
        "from_location_id",
        "to_location_id",
        "from_name",
        "to_name",
        "moved_at",
        "notes",
    ],
    "photos": [
        "id",
        "owner_type",
        "owner_id",
        "kind",
        "filename",
        "original_name",
        "content_type",
        "caption",
        "created_at",
    ],
}

IMPORT_ORDER = [
    "locations",
    "firearms",
    "firearm_serials",
    "range_days",
    "range_day_firearms",
    "cleanings",
    "licenses",
    "location_history",
    "photos",
]


def photo_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "caption": row["caption"],
        "content_type": row["content_type"],
        "original_name": row["original_name"],
        "filename": row["filename"],
        "created_at": row["created_at"],
        "url": f"api/photos/{row['id']}/file",
        "thumb_url": f"api/photos/{row['id']}/thumb",
    }


def list_photos(conn: sqlite3.Connection, owner_type: str, owner_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM photos
        WHERE owner_type = ? AND owner_id = ?
        ORDER BY id
        """,
        (owner_type, owner_id),
    ).fetchall()
    return [photo_dict(row) for row in rows]


def get_photo_row(conn: sqlite3.Connection, photo_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        raise NotFound("Photo not found")
    return row


def _cleaning_event(row: sqlite3.Row) -> dict:
    at = row["cleaned_at"]
    explicit = bool(row["time_explicit"])
    return {
        "date": at[:10],
        "at": at,
        "explicit": explicit,
        "created_at": row["created_at"],
    }


def _range_event(row: sqlite3.Row, rounds: int) -> dict:
    explicit = bool(row["time_explicit"])
    return {
        "date": row["shot_date"],
        "at": row["shot_at"],
        "explicit": explicit,
        "created_at": row["created_at"],
        "rounds": rounds,
    }


def round_stats(conn: sqlite3.Connection, firearm_id: int) -> dict:
    lifetime = int(
        conn.execute(
            "SELECT COALESCE(SUM(rounds), 0) FROM range_day_firearms WHERE firearm_id = ?",
            (firearm_id,),
        ).fetchone()[0]
    )
    cleanings = [
        _cleaning_event(row)
        for row in conn.execute(
            "SELECT cleaned_at, time_explicit, created_at FROM cleanings WHERE firearm_id = ?",
            (firearm_id,),
        )
    ]
    sessions = [
        _range_event(row, int(row["rounds"]))
        for row in conn.execute(
            """
            SELECT rd.shot_date, rd.shot_at, rd.time_explicit, rd.created_at, rdf.rounds
            FROM range_day_firearms rdf
            JOIN range_days rd ON rd.id = rdf.range_day_id
            WHERE rdf.firearm_id = ?
            """,
            (firearm_id,),
        )
    ]
    latest_cleaning = latest_event(cleanings)
    if latest_cleaning is None:
        since = lifetime
    else:
        since = sum(item["rounds"] for item in sessions if happened_after(item, latest_cleaning))
    last_session = latest_event(sessions)
    return {
        "lifetime_rounds": lifetime,
        "rounds_since_cleaning": since,
        "last_cleaned": latest_cleaning["at"] if latest_cleaning else None,
        "last_cleaned_time": display_clock(latest_cleaning["at"], latest_cleaning["explicit"]) if latest_cleaning else "",
        "last_fired": last_session["at"] if last_session else None,
        "last_fired_time": display_clock(last_session["at"], last_session["explicit"]) if last_session else "",
    }


def _firearm_summary(conn: sqlite3.Connection, row: sqlite3.Row, location_name: str | None) -> dict:
    stats = round_stats(conn, row["id"])
    interval = row["cleaning_interval"]
    cover = conn.execute(
        """
        SELECT id FROM photos
        WHERE owner_type = 'firearm' AND owner_id = ? AND kind = 'gallery'
        ORDER BY id LIMIT 1
        """,
        (row["id"],),
    ).fetchone()
    serial_photo = conn.execute(
        """
        SELECT id FROM photos
        WHERE owner_type = 'firearm' AND owner_id = ? AND kind = 'serial'
        ORDER BY id DESC LIMIT 1
        """,
        (row["id"],),
    ).fetchone()
    return {
        "id": row["id"],
        "make": row["make"],
        "model": row["model"],
        "caliber": row["caliber"],
        "serial": row["serial"],
        "firearm_type": row["firearm_type"],
        "purchase_date": row["purchase_date"],
        "purchase_price": cents_to_dollars(row["purchase_price_cents"]),
        "purchased_from": row["purchased_from"],
        "current_value": cents_to_dollars(row["current_value_cents"]),
        "notes": row["notes"],
        "location_id": row["location_id"],
        "location_name": location_name,
        "cleaning_interval": interval,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "cover_photo_id": cover[0] if cover else None,
        "serial_photo_id": serial_photo[0] if serial_photo else None,
        "cleaning_due": bool(interval) and stats["rounds_since_cleaning"] >= interval,
        **stats,
    }


def list_firearms(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT f.*, l.name AS location_name
        FROM firearms f
        LEFT JOIN locations l ON l.id = f.location_id
        ORDER BY f.make COLLATE NOCASE, f.model COLLATE NOCASE, f.id
        """
    ).fetchall()
    return [_firearm_summary(conn, row, row["location_name"]) for row in rows]


def _require_firearm(conn: sqlite3.Connection, firearm_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM firearms WHERE id = ?", (firearm_id,)).fetchone()
    if row is None:
        raise NotFound("Firearm not found")
    return row


def list_serials(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM firearm_serials
        WHERE firearm_id = ?
        ORDER BY sort_order, id
        """,
        (firearm_id,),
    ).fetchall()
    out = []
    for row in rows:
        photos = list_photos(conn, "serial", row["id"])
        out.append(
            {
                "id": row["id"],
                "label": row["label"],
                "serial": row["serial"],
                "sort_order": row["sort_order"],
                "photo": next((photo for photo in photos if photo["kind"] == "serial"), None),
            }
        )
    return out


def location_history(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM location_history
        WHERE firearm_id = ?
        ORDER BY moved_at DESC, id DESC
        """,
        (firearm_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "from_location_id": row["from_location_id"],
            "to_location_id": row["to_location_id"],
            "from_name": row["from_name"],
            "to_name": row["to_name"],
            "moved_at": row["moved_at"],
            "notes": row["notes"],
        }
        for row in rows
    ]


def list_cleanings(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM cleanings
        WHERE firearm_id = ?
        ORDER BY cleaned_at DESC, id DESC
        """,
        (firearm_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "cleaned_at": row["cleaned_at"],
            "time_explicit": bool(row["time_explicit"]),
            "cleaned_time": display_clock(row["cleaned_at"], bool(row["time_explicit"])),
            "notes": row["notes"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def get_firearm(conn: sqlite3.Connection, firearm_id: int) -> dict:
    row = conn.execute(
        """
        SELECT f.*, l.name AS location_name
        FROM firearms f
        LEFT JOIN locations l ON l.id = f.location_id
        WHERE f.id = ?
        """,
        (firearm_id,),
    ).fetchone()
    if row is None:
        raise NotFound("Firearm not found")
    data = _firearm_summary(conn, row, row["location_name"])
    photos = list_photos(conn, "firearm", firearm_id)
    data["serials"] = list_serials(conn, firearm_id)
    data["photos"] = {
        "gallery": [photo for photo in photos if photo["kind"] == "gallery"],
        "serial": next((photo for photo in photos if photo["kind"] == "serial"), None),
        "receipts": [photo for photo in photos if photo["kind"] == "receipt"],
        "documents": [photo for photo in photos if photo["kind"] == "document"],
    }
    data["location_history"] = location_history(conn, firearm_id)
    data["cleanings"] = list_cleanings(conn, firearm_id)
    return data


def _location_name(conn: sqlite3.Connection, location_id: int | None) -> str:
    if location_id is None:
        return ""
    row = conn.execute("SELECT name FROM locations WHERE id = ?", (location_id,)).fetchone()
    if row is None:
        raise BadInput("That location does not exist")
    return row["name"]


def _record_move(
    conn: sqlite3.Connection,
    firearm_id: int,
    old_id: int | None,
    new_id: int | None,
    moved_at: str,
    notes: str,
) -> None:
    if old_id == new_id:
        return
    conn.execute(
        """
        INSERT INTO location_history (
            firearm_id, from_location_id, to_location_id, from_name, to_name, moved_at, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            firearm_id,
            old_id,
            new_id,
            _location_name(conn, old_id) if old_id is not None else "",
            _location_name(conn, new_id) if new_id is not None else "",
            moved_at,
            notes,
        ),
    )


def _optional_location(conn: sqlite3.Connection, value) -> int | None:
    if value is None or value == "":
        return None
    location_id = parse_int(value, "Location", minimum=1)
    _location_name(conn, location_id)
    return location_id


def _firearm_columns(conn: sqlite3.Connection, data: dict, partial: bool) -> dict:
    spec = {
        "make": ("Make", 80, False),
        "model": ("Model", 80, False),
        "caliber": ("Caliber", 80, False),
        "serial": ("Serial number", 120, False),
        "firearm_type": ("Type", 40, False),
        "purchased_from": ("Purchased from", 160, False),
        "notes": ("Notes", 20000, False),
    }
    columns: dict = {}
    for key, (label, limit, required) in spec.items():
        if partial and key not in data:
            continue
        columns[key] = clean_text(data.get(key), label, limit, required=required)
    if not partial or "purchase_date" in data:
        if "purchase_date" in data or not partial:
            columns["purchase_date"] = parse_date(data.get("purchase_date"), "Purchase date")
    if not partial or "purchase_price" in data:
        columns["purchase_price_cents"] = dollars_to_cents(data.get("purchase_price"), "Purchase price")
    if not partial or "current_value" in data:
        columns["current_value_cents"] = dollars_to_cents(data.get("current_value"), "Current value")
    if not partial or "location_id" in data:
        columns["location_id"] = _optional_location(conn, data.get("location_id"))
    if not partial or "cleaning_interval" in data:
        if data.get("cleaning_interval") in (None, ""):
            columns["cleaning_interval"] = None
        else:
            columns["cleaning_interval"] = parse_int(data.get("cleaning_interval"), "Cleaning interval", minimum=1)
    return columns


def _require_identity(make: str, model: str) -> None:
    if not make and not model:
        raise BadInput("Enter a make or a model")


def create_firearm(conn: sqlite3.Connection, data: dict, today: str) -> dict:
    columns = _firearm_columns(conn, data, partial=False)
    _require_identity(columns["make"], columns["model"])
    now = utcnow_iso()
    columns["created_at"] = now
    columns["updated_at"] = now
    keys = list(columns)
    with transaction(conn):
        cursor = conn.execute(
            f"INSERT INTO firearms ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
            [columns[key] for key in keys],
        )
        firearm_id = int(cursor.lastrowid)
        if columns["location_id"] is not None:
            _record_move(conn, firearm_id, None, columns["location_id"], today, "")
    return get_firearm(conn, firearm_id)


def update_firearm(conn: sqlite3.Connection, firearm_id: int, data: dict, today: str) -> dict:
    current = _require_firearm(conn, firearm_id)
    columns = _firearm_columns(conn, data, partial=True)
    make = columns.get("make", current["make"])
    model = columns.get("model", current["model"])
    _require_identity(make, model)
    moved_at = parse_date(data.get("moved_at"), "Date moved") or today
    location_note = clean_text(data.get("location_note"), "Location note", 500)
    columns["updated_at"] = utcnow_iso()
    assignments = ", ".join(f"{key} = ?" for key in columns)
    with transaction(conn):
        conn.execute(
            f"UPDATE firearms SET {assignments} WHERE id = ?",
            [columns[key] for key in columns] + [firearm_id],
        )
        if "location_id" in columns:
            _record_move(
                conn,
                firearm_id,
                current["location_id"],
                columns["location_id"],
                moved_at,
                location_note,
            )
    return get_firearm(conn, firearm_id)


def delete_firearm(conn: sqlite3.Connection, firearm_id: int) -> list[str]:
    _require_firearm(conn, firearm_id)
    serial_ids = [
        row[0]
        for row in conn.execute("SELECT id FROM firearm_serials WHERE firearm_id = ?", (firearm_id,))
    ]
    names = [
        row[0]
        for row in conn.execute(
            "SELECT filename FROM photos WHERE owner_type = 'firearm' AND owner_id = ?",
            (firearm_id,),
        )
    ]
    if serial_ids:
        marks = ",".join("?" for _ in serial_ids)
        names.extend(
            row[0]
            for row in conn.execute(
                f"SELECT filename FROM photos WHERE owner_type = 'serial' AND owner_id IN ({marks})",
                serial_ids,
            )
        )
    now = utcnow_iso()
    with transaction(conn):
        conn.execute(
            "DELETE FROM photos WHERE owner_type = 'firearm' AND owner_id = ?",
            (firearm_id,),
        )
        if serial_ids:
            marks = ",".join("?" for _ in serial_ids)
            conn.execute(
                f"DELETE FROM photos WHERE owner_type = 'serial' AND owner_id IN ({marks})",
                serial_ids,
            )
        conn.execute(
            "UPDATE licenses SET firearm_id = NULL, updated_at = ? WHERE firearm_id = ?",
            (now, firearm_id),
        )
        conn.execute("DELETE FROM firearms WHERE id = ?", (firearm_id,))
    return names


def add_serial(conn: sqlite3.Connection, firearm_id: int, data: dict) -> dict:
    _require_firearm(conn, firearm_id)
    label = clean_text(data.get("label"), "Label", 80, required=True)
    serial = clean_text(data.get("serial"), "Serial number", 120, required=True)
    with transaction(conn):
        sort = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM firearm_serials WHERE firearm_id = ?",
            (firearm_id,),
        ).fetchone()[0]
        cursor = conn.execute(
            """
            INSERT INTO firearm_serials (firearm_id, label, serial, sort_order)
            VALUES (?, ?, ?, ?)
            """,
            (firearm_id, label, serial, sort),
        )
        serial_id = int(cursor.lastrowid)
    row = next(item for item in list_serials(conn, firearm_id) if item["id"] == serial_id)
    return row


def update_serial(conn: sqlite3.Connection, serial_id: int, data: dict) -> dict:
    row = conn.execute("SELECT * FROM firearm_serials WHERE id = ?", (serial_id,)).fetchone()
    if row is None:
        raise NotFound("Serial entry not found")
    label = clean_text(data.get("label", row["label"]), "Label", 80, required=True)
    serial = clean_text(data.get("serial", row["serial"]), "Serial number", 120, required=True)
    with transaction(conn):
        conn.execute(
            "UPDATE firearm_serials SET label = ?, serial = ? WHERE id = ?",
            (label, serial, serial_id),
        )
    return next(item for item in list_serials(conn, row["firearm_id"]) if item["id"] == serial_id)


def delete_serial(conn: sqlite3.Connection, serial_id: int) -> list[str]:
    row = conn.execute("SELECT * FROM firearm_serials WHERE id = ?", (serial_id,)).fetchone()
    if row is None:
        raise NotFound("Serial entry not found")
    names = [
        item[0]
        for item in conn.execute(
            "SELECT filename FROM photos WHERE owner_type = 'serial' AND owner_id = ?",
            (serial_id,),
        )
    ]
    with transaction(conn):
        conn.execute(
            "DELETE FROM photos WHERE owner_type = 'serial' AND owner_id = ?",
            (serial_id,),
        )
        conn.execute("DELETE FROM firearm_serials WHERE id = ?", (serial_id,))
    return names


def _resolve_cleaned(data: dict) -> tuple[str, int]:
    """Return (timestamp, time_explicit). A missing time keeps the row date-only."""
    raw = data.get("cleaned_at")
    has_time_key = "cleaned_time" in data
    if isinstance(raw, str) and "T" in raw and not has_time_key:
        date = parse_date(raw[:10], "Date", required=True)
        clock = parse_clock(raw[11:19], "Time")
        if not clock:
            raise BadInput("Time must be HH:MM")
        return f"{date}T{clock}", 1
    if (raw is None or raw == "") and not has_time_key:
        return local_now_naive(), 1
    date = parse_date(raw, "Date") if raw else local_now_naive()[:10]
    if has_time_key:
        clock = parse_clock(data.get("cleaned_time"), "Time")
        if clock:
            return f"{date}T{clock}", 1
        return f"{date}T00:00:00", 0
    return f"{date}T00:00:00", 0


def add_cleaning(conn: sqlite3.Connection, firearm_id: int, data: dict, today: str) -> dict:
    _require_firearm(conn, firearm_id)
    if not data.get("cleaned_at") and "cleaned_time" not in data:
        cleaned_at, explicit = local_now_naive(), 1
    else:
        cleaned_at, explicit = _resolve_cleaned(data)
    notes = clean_text(data.get("notes"), "Notes", 5000)
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO cleanings (firearm_id, cleaned_at, time_explicit, notes, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (firearm_id, cleaned_at, explicit, notes, utcnow_iso()),
        )
    return get_firearm(conn, firearm_id)


def _insert_photo(conn: sqlite3.Connection, owner_type: str, owner_id: int, kind: str, caption: str, stored: dict) -> tuple[dict, list[str]]:
    allowed = kinds_for(owner_type)
    if kind not in allowed:
        raise BadInput("That attachment doesn't belong here")
    caption = clean_text(caption, "Caption", 300)
    old: list[str] = []
    with transaction(conn):
        if is_singleton(owner_type, kind):
            old = [
                row[0]
                for row in conn.execute(
                    """
                    SELECT filename FROM photos
                    WHERE owner_type = ? AND owner_id = ? AND kind = ?
                    """,
                    (owner_type, owner_id, kind),
                )
            ]
            conn.execute(
                """
                DELETE FROM photos
                WHERE owner_type = ? AND owner_id = ? AND kind = ?
                """,
                (owner_type, owner_id, kind),
            )
        cursor = conn.execute(
            """
            INSERT INTO photos (
                owner_type, owner_id, kind, filename, original_name, content_type, caption, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                owner_type,
                owner_id,
                kind,
                stored["filename"],
                stored["original_name"],
                stored["content_type"],
                caption,
                utcnow_iso(),
            ),
        )
        photo_id = int(cursor.lastrowid)
    row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    return photo_dict(row), old


def add_owner_photo(conn: sqlite3.Connection, owner_type: str, owner_id: int, kind: str, caption: str, stored: dict) -> tuple[dict, list[str]]:
    if owner_type == "firearm":
        _require_firearm(conn, owner_id)
    elif owner_type == "serial":
        if conn.execute("SELECT 1 FROM firearm_serials WHERE id = ?", (owner_id,)).fetchone() is None:
            raise NotFound("Serial entry not found")
    elif owner_type == "range_day":
        if conn.execute("SELECT 1 FROM range_days WHERE id = ?", (owner_id,)).fetchone() is None:
            raise NotFound("Range day not found")
    elif owner_type == "license":
        if conn.execute("SELECT 1 FROM licenses WHERE id = ?", (owner_id,)).fetchone() is None:
            raise NotFound("License not found")
    else:
        raise BadInput("Unknown photo owner")
    return _insert_photo(conn, owner_type, owner_id, kind, caption, stored)


def delete_photo(conn: sqlite3.Connection, photo_id: int) -> str:
    row = get_photo_row(conn, photo_id)
    with transaction(conn):
        conn.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
    return row["filename"]


def list_locations(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT l.*,
               (SELECT COUNT(*) FROM firearms f WHERE f.location_id = l.id) AS gun_count
        FROM locations l
        ORDER BY l.sort_order, l.name COLLATE NOCASE
        """
    ).fetchall()
    return [dict(row) for row in rows]


def create_location(conn: sqlite3.Connection, data: dict) -> dict:
    name = clean_text(data.get("name"), "Name", 100, required=True)
    try:
        with transaction(conn):
            sort = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM locations").fetchone()[0]
            cursor = conn.execute(
                "INSERT INTO locations (name, sort_order, created_at) VALUES (?, ?, ?)",
                (name, sort, utcnow_iso()),
            )
            location_id = int(cursor.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise BadInput("A location with that name already exists") from exc
    return next(item for item in list_locations(conn) if item["id"] == location_id)


def update_location(conn: sqlite3.Connection, location_id: int, data: dict) -> dict:
    if conn.execute("SELECT 1 FROM locations WHERE id = ?", (location_id,)).fetchone() is None:
        raise NotFound("Location not found")
    name = clean_text(data.get("name"), "Name", 100, required=True)
    try:
        with transaction(conn):
            conn.execute("UPDATE locations SET name = ? WHERE id = ?", (name, location_id))
    except sqlite3.IntegrityError as exc:
        raise BadInput("A location with that name already exists") from exc
    return next(item for item in list_locations(conn) if item["id"] == location_id)


def delete_location(conn: sqlite3.Connection, location_id: int) -> None:
    if conn.execute("SELECT 1 FROM locations WHERE id = ?", (location_id,)).fetchone() is None:
        raise NotFound("Location not found")
    used = conn.execute(
        "SELECT COUNT(*) FROM firearms WHERE location_id = ?",
        (location_id,),
    ).fetchone()[0]
    if used:
        raise Conflict("Move the firearms out of this location before deleting it")
    with transaction(conn):
        conn.execute("DELETE FROM locations WHERE id = ?", (location_id,))


def _parse_guns(conn: sqlite3.Connection, raw) -> list[dict]:
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise BadInput("Guns must be a list")
    seen: set[int] = set()
    guns = []
    for item in raw:
        if not isinstance(item, dict):
            raise BadInput("Each gun entry needs a firearm and a round count")
        firearm_id = parse_int(item.get("firearm_id"), "Firearm", minimum=1)
        rounds = parse_int(item.get("rounds", 0), "Rounds", minimum=0)
        if firearm_id in seen:
            raise BadInput("Each firearm can only be listed once on a range day")
        seen.add(firearm_id)
        if conn.execute("SELECT 1 FROM firearms WHERE id = ?", (firearm_id,)).fetchone() is None:
            raise BadInput("One of the selected firearms no longer exists")
        guns.append({"firearm_id": firearm_id, "rounds": rounds})
    return guns


def _range_day_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    guns = conn.execute(
        """
        SELECT rdf.firearm_id, rdf.rounds, f.make, f.model, f.caliber, f.serial
        FROM range_day_firearms rdf
        JOIN firearms f ON f.id = rdf.firearm_id
        WHERE rdf.range_day_id = ?
        ORDER BY f.make COLLATE NOCASE, f.model COLLATE NOCASE, f.id
        """,
        (row["id"],),
    ).fetchall()
    gun_rows = [dict(gun) for gun in guns]
    photos = [photo for photo in list_photos(conn, "range_day", row["id"]) if photo["kind"] == "target"]
    explicit = bool(row["time_explicit"])
    return {
        "id": row["id"],
        "shot_date": row["shot_date"],
        "shot_at": row["shot_at"],
        "shot_time": display_clock(row["shot_at"], explicit),
        "time_explicit": explicit,
        "location": row["location"],
        "weather": row["weather"],
        "notes": row["notes"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "guns": gun_rows,
        "total_rounds": sum(gun["rounds"] for gun in gun_rows),
        "photos": photos,
    }


def list_range_days(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM range_days ORDER BY shot_at DESC, id DESC"
    ).fetchall()
    out = []
    for row in rows:
        agg = conn.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(rounds), 0)
            FROM range_day_firearms WHERE range_day_id = ?
            """,
            (row["id"],),
        ).fetchone()
        cover = conn.execute(
            """
            SELECT id FROM photos
            WHERE owner_type = 'range_day' AND owner_id = ? AND kind = 'target'
            ORDER BY id LIMIT 1
            """,
            (row["id"],),
        ).fetchone()
        out.append(
            {
                "id": row["id"],
                "shot_date": row["shot_date"],
                "shot_at": row["shot_at"],
                "shot_time": display_clock(row["shot_at"], bool(row["time_explicit"])),
                "time_explicit": bool(row["time_explicit"]),
                "location": row["location"],
                "weather": row["weather"],
                "notes": row["notes"],
                "gun_count": int(agg[0]),
                "total_rounds": int(agg[1]),
                "cover_photo_id": cover[0] if cover else None,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )
    return out


def get_range_day(conn: sqlite3.Connection, day_id: int) -> dict:
    row = conn.execute("SELECT * FROM range_days WHERE id = ?", (day_id,)).fetchone()
    if row is None:
        raise NotFound("Range day not found")
    return _range_day_dict(conn, row)


def _write_guns(conn: sqlite3.Connection, day_id: int, guns: list[dict]) -> None:
    conn.execute("DELETE FROM range_day_firearms WHERE range_day_id = ?", (day_id,))
    for gun in guns:
        conn.execute(
            """
            INSERT INTO range_day_firearms (range_day_id, firearm_id, rounds)
            VALUES (?, ?, ?)
            """,
            (day_id, gun["firearm_id"], gun["rounds"]),
        )


def _resolve_shot(data: dict, existing: sqlite3.Row | None = None) -> tuple[str, str, int]:
    """Return (calendar date, timestamp, time_explicit).

    Omitting the time on a new or edited day leaves it date-only. Omitting
    the date entirely defaults to the current local time.
    """
    raw_at = data.get("shot_at")
    if isinstance(raw_at, str) and raw_at.strip():
        at = raw_at.strip()
        date = parse_date(at[:10], "Date", required=True)
        clock = parse_clock(at[11:19] if len(at) >= 19 else "", "Time")
        if not clock:
            raise BadInput("Time must be HH:MM")
        return date, f"{date}T{clock}", 1
    if existing is None and "shot_date" not in data:
        now = local_now_naive()
        return now[:10], now, 1
    date = existing["shot_date"] if existing is not None else None
    if "shot_date" in data or existing is None:
        date = parse_date(data.get("shot_date"), "Date", required=True)
    if "shot_time" in data:
        clock = parse_clock(data.get("shot_time"), "Time")
        if clock:
            return date, f"{date}T{clock}", 1
        return date, f"{date}T00:00:00", 0
    if existing is not None and existing["time_explicit"]:
        return date, f"{date}T{existing['shot_at'][11:19]}", 1
    return date, f"{date}T00:00:00", 0


def create_range_day(conn: sqlite3.Connection, data: dict) -> dict:
    shot_date, shot_at, explicit = _resolve_shot(data)
    location = clean_text(data.get("location"), "Location", 200)
    weather = clean_text(data.get("weather"), "Weather", 80)
    notes = clean_text(data.get("notes"), "Notes", 20000)
    guns = _parse_guns(conn, data.get("guns") or [])
    now = utcnow_iso()
    with transaction(conn):
        cursor = conn.execute(
            """
            INSERT INTO range_days (
                shot_date, shot_at, time_explicit, location, weather, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (shot_date, shot_at, explicit, location, weather, notes, now, now),
        )
        day_id = int(cursor.lastrowid)
        _write_guns(conn, day_id, guns)
    return get_range_day(conn, day_id)


def update_range_day(conn: sqlite3.Connection, day_id: int, data: dict) -> dict:
    current = conn.execute("SELECT * FROM range_days WHERE id = ?", (day_id,)).fetchone()
    if current is None:
        raise NotFound("Range day not found")
    shot_date = current["shot_date"]
    shot_at = current["shot_at"]
    explicit = int(current["time_explicit"])
    location = current["location"]
    weather = current["weather"]
    notes = current["notes"]
    if any(key in data for key in ("shot_date", "shot_time", "shot_at")):
        shot_date, shot_at, explicit = _resolve_shot(data, current)
    if "location" in data:
        location = clean_text(data.get("location"), "Location", 200)
    if "weather" in data:
        weather = clean_text(data.get("weather"), "Weather", 80)
    if "notes" in data:
        notes = clean_text(data.get("notes"), "Notes", 20000)
    guns = _parse_guns(conn, data["guns"]) if "guns" in data else None
    with transaction(conn):
        conn.execute(
            """
            UPDATE range_days
            SET shot_date = ?, shot_at = ?, time_explicit = ?, location = ?, weather = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (shot_date, shot_at, explicit, location, weather, notes, utcnow_iso(), day_id),
        )
        if guns is not None:
            _write_guns(conn, day_id, guns)
    return get_range_day(conn, day_id)


def delete_range_day(conn: sqlite3.Connection, day_id: int) -> list[str]:
    if conn.execute("SELECT 1 FROM range_days WHERE id = ?", (day_id,)).fetchone() is None:
        raise NotFound("Range day not found")
    names = [
        row[0]
        for row in conn.execute(
            "SELECT filename FROM photos WHERE owner_type = 'range_day' AND owner_id = ?",
            (day_id,),
        )
    ]
    with transaction(conn):
        conn.execute(
            "DELETE FROM photos WHERE owner_type = 'range_day' AND owner_id = ?",
            (day_id,),
        )
        conn.execute("DELETE FROM range_days WHERE id = ?", (day_id,))
    return names


def license_timing(expiration: str | None, today: date, window: int) -> dict:
    if not expiration:
        return {"days_until_expiration": None, "expiring_soon": False, "expired": False}
    days = (date.fromisoformat(expiration) - today).days
    return {
        "days_until_expiration": days,
        "expiring_soon": days <= window,
        "expired": days < 0,
    }


def _license_dict(conn: sqlite3.Connection, row: sqlite3.Row, today: date, window: int) -> dict:
    timing = license_timing(row["expiration_date"], today, window)
    firearm_label = None
    if row["firearm_id"] is not None:
        gun = conn.execute(
            "SELECT make, model, serial FROM firearms WHERE id = ?",
            (row["firearm_id"],),
        ).fetchone()
        if gun is not None:
            firearm_label = " ".join(part for part in (gun["make"], gun["model"]) if part).strip()
            if gun["serial"]:
                firearm_label = f"{firearm_label} · {gun['serial']}".strip(" ·")
    photos = list_photos(conn, "license", row["id"])
    return {
        "id": row["id"],
        "doc_type": row["doc_type"],
        "issuing_state": row["issuing_state"],
        "license_number": row["license_number"],
        "holder_name": row["holder_name"],
        "issue_date": row["issue_date"],
        "expiration_date": row["expiration_date"],
        "notes": row["notes"],
        "firearm_id": row["firearm_id"],
        "firearm_label": firearm_label,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "photos": {
            "front": next((photo for photo in photos if photo["kind"] == "front"), None),
            "back": next((photo for photo in photos if photo["kind"] == "back"), None),
        },
        **timing,
    }


def list_licenses(conn: sqlite3.Connection, today: date, window: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM licenses
        ORDER BY CASE WHEN expiration_date IS NULL THEN 1 ELSE 0 END,
                 expiration_date,
                 doc_type COLLATE NOCASE,
                 id
        """
    ).fetchall()
    return [_license_dict(conn, row, today, window) for row in rows]


def get_license(conn: sqlite3.Connection, license_id: int, today: date, window: int) -> dict:
    row = conn.execute("SELECT * FROM licenses WHERE id = ?", (license_id,)).fetchone()
    if row is None:
        raise NotFound("License not found")
    return _license_dict(conn, row, today, window)


def _license_columns(conn: sqlite3.Connection, data: dict, partial: bool, current: sqlite3.Row | None = None) -> dict:
    columns: dict = {}
    if not partial or "doc_type" in data:
        columns["doc_type"] = clean_text(data.get("doc_type"), "Type", 80, required=True)
    if not partial or "issuing_state" in data:
        columns["issuing_state"] = clean_text(data.get("issuing_state"), "Issuing state", 40)
    if not partial or "license_number" in data:
        columns["license_number"] = clean_text(data.get("license_number"), "License number", 120)
    if not partial or "holder_name" in data:
        columns["holder_name"] = clean_text(data.get("holder_name"), "Holder name", 120)
    if not partial or "issue_date" in data:
        columns["issue_date"] = parse_date(data.get("issue_date"), "Issue date")
    if not partial or "expiration_date" in data:
        columns["expiration_date"] = parse_date(data.get("expiration_date"), "Expiration date")
    if not partial or "notes" in data:
        columns["notes"] = clean_text(data.get("notes"), "Notes", 20000)
    if not partial or "firearm_id" in data:
        if data.get("firearm_id") in (None, ""):
            columns["firearm_id"] = None
        else:
            firearm_id = parse_int(data.get("firearm_id"), "Firearm", minimum=1)
            _require_firearm(conn, firearm_id)
            columns["firearm_id"] = firearm_id
    if current is not None and "doc_type" not in columns and not current["doc_type"]:
        raise BadInput("Type is required")
    return columns


def create_license(conn: sqlite3.Connection, data: dict, today: date, window: int) -> dict:
    columns = _license_columns(conn, data, partial=False)
    now = utcnow_iso()
    columns["created_at"] = now
    columns["updated_at"] = now
    keys = list(columns)
    with transaction(conn):
        cursor = conn.execute(
            f"INSERT INTO licenses ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
            [columns[key] for key in keys],
        )
        license_id = int(cursor.lastrowid)
    return get_license(conn, license_id, today, window)


def update_license(conn: sqlite3.Connection, license_id: int, data: dict, today: date, window: int) -> dict:
    current = conn.execute("SELECT * FROM licenses WHERE id = ?", (license_id,)).fetchone()
    if current is None:
        raise NotFound("License not found")
    columns = _license_columns(conn, data, partial=True, current=current)
    doc_type = columns.get("doc_type", current["doc_type"])
    if not doc_type:
        raise BadInput("Type is required")
    columns["updated_at"] = utcnow_iso()
    assignments = ", ".join(f"{key} = ?" for key in columns)
    with transaction(conn):
        conn.execute(
            f"UPDATE licenses SET {assignments} WHERE id = ?",
            [columns[key] for key in columns] + [license_id],
        )
    return get_license(conn, license_id, today, window)


def delete_license(conn: sqlite3.Connection, license_id: int) -> list[str]:
    if conn.execute("SELECT 1 FROM licenses WHERE id = ?", (license_id,)).fetchone() is None:
        raise NotFound("License not found")
    names = [
        row[0]
        for row in conn.execute(
            "SELECT filename FROM photos WHERE owner_type = 'license' AND owner_id = ?",
            (license_id,),
        )
    ]
    with transaction(conn):
        conn.execute(
            "DELETE FROM photos WHERE owner_type = 'license' AND owner_id = ?",
            (license_id,),
        )
        conn.execute("DELETE FROM licenses WHERE id = ?", (license_id,))
    return names


def dashboard(conn: sqlite3.Connection, today: date, window: int) -> dict:
    firearms = list_firearms(conn)
    due = [gun for gun in firearms if gun["cleaning_due"]]
    due.sort(key=lambda gun: gun["rounds_since_cleaning"], reverse=True)
    recent = list_range_days(conn)[:6]
    expiring = [
        item
        for item in list_licenses(conn, today, window)
        if item["expiring_soon"]
    ]
    expiring.sort(key=lambda item: item["days_until_expiration"] if item["days_until_expiration"] is not None else 99999)
    values = [gun["current_value"] for gun in firearms if gun["current_value"] is not None]
    total_value = round(sum(values), 2) if values else 0
    last = conn.execute("SELECT MAX(shot_date) FROM range_days").fetchone()[0]
    days_since = None
    if last:
        days_since = (today - date.fromisoformat(last)).days
    year = str(today.year)
    this_year = conn.execute(
        "SELECT COUNT(*) FROM range_days WHERE shot_date >= ? AND shot_date <= ?",
        (f"{year}-01-01", f"{year}-12-31"),
    ).fetchone()[0]
    return {
        "firearm_count": len(firearms),
        "total_value": total_value,
        "total_rounds": sum(gun["lifetime_rounds"] for gun in firearms),
        "days_since_range": days_since,
        "range_days_this_year": int(this_year),
        "due_for_cleaning": due,
        "recent_range_days": recent,
        "expiring_licenses": expiring[:6],
    }


def dump_all(conn: sqlite3.Connection) -> dict:
    payload = {}
    for table, columns in TABLES.items():
        rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY id").fetchall()
        payload[table] = [{column: row[column] for column in columns} for row in rows]
    return payload


def load_dump(conn: sqlite3.Connection, payload: dict) -> None:
    with transaction(conn):
        for table in IMPORT_ORDER:
            columns = TABLES[table]
            for row in payload.get(table, []):
                conn.execute(
                    f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                    [row[column] for column in columns],
                )


def local_today() -> str:
    return datetime.now().astimezone().date().isoformat()


def parse_today(value: str | None = None) -> date:
    raw = value or local_today()
    return date.fromisoformat(raw)
