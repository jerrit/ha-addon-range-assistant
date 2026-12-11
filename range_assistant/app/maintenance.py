"""Parts with round-count replacement intervals.

A part (recoil spring, extractor, ...) has an optional interval in rounds and
a history of installs. Each install records the gun's lifetime round count
at that moment, and lifetime includes rounds fired before tracking and
adjustments. Rounds on the current part = lifetime now - lifetime at install.
Replacing a part adds an install; history is never overwritten.
"""

from __future__ import annotations

import sqlite3

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.rounds import local_now_naive
from app.validate import clean_text, parse_date, parse_int


def _lifetime(conn: sqlite3.Connection, firearm_id: int) -> int:
    from app.repository import round_stats

    return round_stats(conn, firearm_id)["lifetime_rounds"]


def _require_gun(conn: sqlite3.Connection, firearm_id: int) -> None:
    if conn.execute("SELECT 1 FROM firearms WHERE id = ?", (firearm_id,)).fetchone() is None:
        raise NotFound("Firearm not found")


def _require_part(conn: sqlite3.Connection, part_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM parts WHERE id = ?", (part_id,)).fetchone()
    if row is None:
        raise NotFound("Part not found")
    return row


def _require_install(conn: sqlite3.Connection, install_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM part_installs WHERE id = ?", (install_id,)).fetchone()
    if row is None:
        raise NotFound("Part history entry not found")
    return row


def _part_dict(conn: sqlite3.Connection, row: sqlite3.Row, lifetime: int) -> dict:
    installs = [
        dict(r)
        for r in conn.execute(
            "SELECT id, installed_on, installed_at_rounds, notes, created_at FROM part_installs WHERE part_id = ? ORDER BY installed_at_rounds DESC, installed_on DESC, id DESC",
            (row["id"],),
        )
    ]
    # Rounds each older install lasted = the next install's count minus its own.
    for index, item in enumerate(installs):
        newer = installs[index - 1] if index > 0 else None
        item["current"] = index == 0
        item["rounds_used"] = (newer["installed_at_rounds"] - item["installed_at_rounds"]) if newer else max(0, lifetime - item["installed_at_rounds"])
    current = installs[0] if installs else None
    on_part = max(0, lifetime - current["installed_at_rounds"]) if current else 0
    interval = row["interval_rounds"]
    return {
        "id": row["id"],
        "firearm_id": row["firearm_id"],
        "name": row["name"],
        "interval_rounds": interval,
        "notes": row["notes"],
        "installed_on": current["installed_on"] if current else None,
        "installed_at_rounds": current["installed_at_rounds"] if current else 0,
        "rounds_on_part": on_part,
        "remaining": (interval - on_part) if interval else None,
        "due": bool(interval) and on_part >= interval,
        "history": installs,
    }


def list_parts(conn: sqlite3.Connection, firearm_id: int, lifetime: int | None = None) -> list[dict]:
    if lifetime is None:
        lifetime = _lifetime(conn, firearm_id)
    rows = conn.execute("SELECT * FROM parts WHERE firearm_id = ? ORDER BY name COLLATE NOCASE, id", (firearm_id,)).fetchall()
    return [_part_dict(conn, row, lifetime) for row in rows]


def get_part(conn: sqlite3.Connection, part_id: int) -> dict:
    row = _require_part(conn, part_id)
    return _part_dict(conn, row, _lifetime(conn, row["firearm_id"]))


def _interval(value) -> int | None:
    if value in (None, ""):
        return None
    return parse_int(value, "Replace every (rounds)", minimum=1)


def _install_point(data: dict, lifetime: int) -> int:
    """Where on the lifetime count this install happened.

    'installed_at_rounds' is the gun's lifetime count at install; 'rounds_on_part'
    (rounds the part already has) is easier for an existing part. Default: now.
    """
    if data.get("installed_at_rounds") not in (None, ""):
        return parse_int(data.get("installed_at_rounds"), "Installed at (lifetime rounds)", minimum=0)
    if data.get("rounds_on_part") not in (None, ""):
        used = parse_int(data.get("rounds_on_part"), "Rounds on this part", minimum=0)
        return max(0, lifetime - used)
    return lifetime


def create_part(conn: sqlite3.Connection, firearm_id: int, data: dict) -> dict:
    _require_gun(conn, firearm_id)
    name = clean_text(data.get("name"), "Part", 80)
    if not name:
        raise BadInput("Name the part, for example Recoil spring")
    interval = _interval(data.get("interval_rounds"))
    notes = clean_text(data.get("notes"), "Notes", 2000)
    lifetime = _lifetime(conn, firearm_id)
    at = _install_point(data, lifetime)
    on = parse_date(data.get("installed_on"), "Installed on") or local_now_naive()[:10]
    now = utcnow_iso()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO parts (firearm_id, name, interval_rounds, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (firearm_id, name, interval, notes, now, now),
        )
        conn.execute(
            "INSERT INTO part_installs (part_id, installed_on, installed_at_rounds, notes, created_at) VALUES (?, ?, ?, ?, ?)",
            (cur.lastrowid, on, at, clean_text(data.get("install_notes"), "Notes", 2000), now),
        )
    return get_part(conn, cur.lastrowid)


def update_part(conn: sqlite3.Connection, part_id: int, data: dict) -> dict:
    row = _require_part(conn, part_id)
    name = clean_text(data["name"], "Part", 80) if "name" in data else row["name"]
    if not name:
        raise BadInput("Name the part")
    interval = _interval(data.get("interval_rounds")) if "interval_rounds" in data else row["interval_rounds"]
    notes = clean_text(data["notes"], "Notes", 2000) if "notes" in data else row["notes"]
    with transaction(conn):
        conn.execute("UPDATE parts SET name = ?, interval_rounds = ?, notes = ?, updated_at = ? WHERE id = ?", (name, interval, notes, utcnow_iso(), part_id))
    return get_part(conn, part_id)


def replace_part(conn: sqlite3.Connection, part_id: int, data: dict) -> dict:
    row = _require_part(conn, part_id)
    lifetime = _lifetime(conn, row["firearm_id"])
    at = _install_point(data, lifetime)
    latest = conn.execute("SELECT MAX(installed_at_rounds) FROM part_installs WHERE part_id = ?", (part_id,)).fetchone()[0]
    if latest is not None and at < latest:
        raise BadInput("A replacement can't come before the current part was installed")
    on = parse_date(data.get("installed_on"), "Replaced on") or local_now_naive()[:10]
    with transaction(conn):
        conn.execute(
            "INSERT INTO part_installs (part_id, installed_on, installed_at_rounds, notes, created_at) VALUES (?, ?, ?, ?, ?)",
            (part_id, on, at, clean_text(data.get("notes"), "Notes", 2000), utcnow_iso()),
        )
    return get_part(conn, part_id)


def update_install(conn: sqlite3.Connection, install_id: int, data: dict) -> dict:
    item = _require_install(conn, install_id)
    on = parse_date(data["installed_on"], "Date") if data.get("installed_on") else item["installed_on"]
    at = parse_int(data["installed_at_rounds"], "Installed at (lifetime rounds)", minimum=0) if data.get("installed_at_rounds") not in (None, "") else item["installed_at_rounds"]
    notes = clean_text(data["notes"], "Notes", 2000) if "notes" in data else item["notes"]
    with transaction(conn):
        conn.execute("UPDATE part_installs SET installed_on = ?, installed_at_rounds = ?, notes = ? WHERE id = ?", (on, at, notes, install_id))
    return get_part(conn, item["part_id"])


def delete_install(conn: sqlite3.Connection, install_id: int) -> dict:
    item = _require_install(conn, install_id)
    count = conn.execute("SELECT COUNT(*) FROM part_installs WHERE part_id = ?", (item["part_id"],)).fetchone()[0]
    if count <= 1:
        raise BadInput("That's the only history entry. Delete the part instead.")
    with transaction(conn):
        conn.execute("DELETE FROM part_installs WHERE id = ?", (install_id,))
    return get_part(conn, item["part_id"])


def delete_part(conn: sqlite3.Connection, part_id: int) -> None:
    _require_part(conn, part_id)
    with transaction(conn):
        conn.execute("DELETE FROM parts WHERE id = ?", (part_id,))
