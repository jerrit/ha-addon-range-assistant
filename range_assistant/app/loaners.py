"""Loaner guns: a buddy's gun shot at the range.

A loaner is a row in ``firearms`` with ``is_loaner = 1``. That lets it reuse the
whole Range Mode and range-day logic. It is never part of the collection:
``list_firearms`` leaves loaners out, and so do the collection count, the
insurance report, recall watch, maintenance, batteries, trackers and the
per-gun MQTT sensors. Its rounds still count as rounds he fired.
"""

from __future__ import annotations

import sqlite3

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.repository import get_firearm, list_loaners
from app.validate import clean_text

TYPES = ("Pistol", "Rifle", "Shotgun")


def _require_loaner(conn: sqlite3.Connection, loaner_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM firearms WHERE id = ? AND is_loaner = 1", (loaner_id,)).fetchone()
    if row is None:
        raise NotFound("Loaner not found")
    return row


def _fields(data: dict, partial: bool) -> dict:
    out: dict = {}
    if not partial or "name" in data:
        name = clean_text(data.get("name"), "Make and model", 120)
        if not name:
            raise BadInput("Enter the make and model")
        out["model"] = name
        out["make"] = ""
    if not partial or "caliber" in data:
        out["caliber"] = clean_text(data.get("caliber"), "Caliber", 80)
    if not partial or "owner_name" in data:
        out["owner_name"] = clean_text(data.get("owner_name"), "Owner", 80)
    if not partial or "firearm_type" in data:
        kind = clean_text(data.get("firearm_type"), "Type", 40) or "Pistol"
        match = next((item for item in TYPES if item.lower() == kind.lower()), None)
        if match is None:
            raise BadInput("Type must be pistol, rifle, or shotgun")
        out["firearm_type"] = match
    return out


def create_loaner(conn: sqlite3.Connection, data: dict) -> dict:
    columns = _fields(data, partial=False)
    now = utcnow_iso()
    columns.update(is_loaner=1, created_at=now, updated_at=now)
    keys = list(columns)
    with transaction(conn):
        cursor = conn.execute(
            f"INSERT INTO firearms ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
            [columns[key] for key in keys],
        )
        loaner_id = int(cursor.lastrowid)
    return get_loaner(conn, loaner_id)


def update_loaner(conn: sqlite3.Connection, loaner_id: int, data: dict) -> dict:
    _require_loaner(conn, loaner_id)
    columns = _fields(data, partial=True)
    if columns:
        columns["updated_at"] = utcnow_iso()
        with transaction(conn):
            conn.execute(
                f"UPDATE firearms SET {', '.join(f'{key} = ?' for key in columns)} WHERE id = ?",
                [*columns.values(), loaner_id],
            )
    return get_loaner(conn, loaner_id)


def _history(conn: sqlite3.Connection, loaner_id: int) -> list[dict]:
    return [
        {"range_day_id": row["id"], "shot_date": row["shot_date"], "location": row["location"], "rounds": int(row["rounds"])}
        for row in conn.execute(
            """
            SELECT d.id, d.shot_date, d.location, rdf.rounds
            FROM range_day_firearms rdf JOIN range_days d ON d.id = rdf.range_day_id
            WHERE rdf.firearm_id = ?
            ORDER BY d.shot_at DESC, d.id DESC
            """,
            (loaner_id,),
        )
    ]


def _wish_match(conn: sqlite3.Connection, row: sqlite3.Row) -> int | None:
    """The open wish list item for this loaner, if there is one."""
    hit = conn.execute("SELECT id FROM wishlist WHERE loaner_id = ? AND status = 'wanted' ORDER BY id LIMIT 1", (row["id"],)).fetchone()
    if hit:
        return int(hit["id"])
    name = " ".join(part for part in (row["make"], row["model"]) if part).strip().lower()
    for wish in conn.execute("SELECT id, name, make, model FROM wishlist WHERE status = 'wanted'"):
        label = " ".join(part for part in (wish["make"], wish["model"]) if part).strip().lower() or (wish["name"] or "").strip().lower()
        if name and label == name:
            return int(wish["id"])
    return None


def get_loaner(conn: sqlite3.Connection, loaner_id: int) -> dict:
    row = _require_loaner(conn, loaner_id)
    data = get_firearm(conn, loaner_id)
    history = _history(conn, loaner_id)
    active = conn.execute(
        """
        SELECT COALESCE(SUM(t.delta), 0) FROM range_session_taps t JOIN range_sessions s ON s.id = t.session_id
        WHERE t.firearm_id = ? AND t.kind = 'rounds' AND s.status = 'active'
        """,
        (loaner_id,),
    ).fetchone()[0]
    data["history"] = history
    data["range_day_count"] = len(history)
    data["rounds_fired"] = sum(item["rounds"] for item in history)
    data["live_rounds"] = int(active)
    data["last_shot"] = history[0]["shot_date"] if history else None
    data["wish_id"] = _wish_match(conn, row)
    data["name"] = " ".join(part for part in (row["make"], row["model"]) if part)
    return data


def list_all(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for item in list_loaners(conn):
        history = _history(conn, item["id"])
        item["range_day_count"] = len(history)
        item["rounds_fired"] = sum(entry["rounds"] for entry in history)
        item["last_shot"] = history[0]["shot_date"] if history else None
        item["name"] = " ".join(part for part in (item["make"], item["model"]) if part)
        out.append(item)
    return out


def delete_loaner(conn: sqlite3.Connection, loaner_id: int) -> None:
    """Remove a loaner. Refused once it has range history, so no logged rounds are lost."""
    _require_loaner(conn, loaner_id)
    used = conn.execute("SELECT COUNT(*) FROM range_day_firearms WHERE firearm_id = ?", (loaner_id,)).fetchone()[0]
    live = conn.execute(
        "SELECT COUNT(*) FROM range_session_guns sg JOIN range_sessions s ON s.id = sg.session_id WHERE sg.firearm_id = ? AND s.status = 'active'",
        (loaner_id,),
    ).fetchone()[0]
    if used or live:
        raise BadInput("This loaner is on a range day or in the running session, so it stays to keep the history. You can still edit it.")
    with transaction(conn):
        conn.execute("DELETE FROM firearms WHERE id = ?", (loaner_id,))


def convert_loaner(conn: sqlite3.Connection, loaner_id: int) -> dict:
    """'I bought it': the loaner becomes an owned firearm, keeping its id and range history."""
    row = _require_loaner(conn, loaner_id)
    with transaction(conn):
        conn.execute("UPDATE firearms SET is_loaner = 0, updated_at = ? WHERE id = ?", (utcnow_iso(), loaner_id))
    return get_firearm(conn, row["id"])


def wish_from_loaner(conn: sqlite3.Connection, loaner_id: int) -> dict:
    """Add the loaner to the wish list, prefilled, with a note about when he shot it."""
    from app import wishlist

    row = _require_loaner(conn, loaner_id)
    existing = _wish_match(conn, row)
    if existing:
        return {"wish": wishlist.get_wish(conn, existing), "created": False}
    history = _history(conn, loaner_id)
    owner = (row["owner_name"] or "").strip()
    who = f" ({owner}'s)" if owner else ""
    when = f" on {history[0]['shot_date']}" if history else ""
    note = f"Shot it as a loaner{who}{when}."
    name = " ".join(part for part in (row["make"], row["model"]) if part)
    wish = wishlist.create_wish(
        conn,
        {"name": name, "kind": "gun", "make": row["make"], "model": row["model"], "caliber": row["caliber"], "notes": note},
    )
    with transaction(conn):
        conn.execute("UPDATE wishlist SET loaner_id = ? WHERE id = ?", (loaner_id, wish["id"]))
    return {"wish": wishlist.get_wish(conn, wish["id"]), "created": True}
