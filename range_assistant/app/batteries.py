"""Batteries for optics and lights: type, last change, change interval, history.

A battery is due when today is on or after the last-changed date plus the
interval in months. An accessory with a type but no change date is never
flagged (nothing to count from); the UI asks for the date instead.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.validate import clean_text, parse_date, parse_int

BATTERY_TYPES = ("CR2032", "CR123A", "18650", "AA", "AAA", "Other")
DEFAULT_MONTHS = 12
_BATTERY_WORDS = ("optic", "red dot", "reddot", "dot", "sight", "reflex", "holographic", "light", "wml", "laser", "flashlight")


def is_battery_kind(kind: str | None) -> bool:
    text = (kind or "").lower()
    return any(word in text for word in _BATTERY_WORDS)


def clean_type(value) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise BadInput("Battery type is invalid")
    for known in BATTERY_TYPES:
        if value.strip().lower() == known.lower():
            return known
    raise BadInput("Battery type must be CR2032, CR123A, 18650, AA, AAA or other")


def add_months(start: date, months: int) -> date:
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def battery_columns(data: dict, partial: bool, current: sqlite3.Row | None = None) -> dict:
    """Battery columns for the accessory row from a request body; the interval defaults to 12 months."""
    keys = ("battery_type", "battery_changed_on", "battery_interval_months")
    if partial and not any(key in data for key in keys):
        return {}
    have = current is not None
    kind = clean_type(data.get("battery_type")) if "battery_type" in data else (current["battery_type"] if have else "")
    changed = (
        parse_date(data.get("battery_changed_on"), "Battery last changed")
        if "battery_changed_on" in data
        else (current["battery_changed_on"] if have else None)
    )
    if "battery_interval_months" in data:
        raw = data.get("battery_interval_months")
        interval = None if raw in (None, "") else parse_int(raw, "Battery interval (months)", minimum=1)
        if interval is not None and interval > 120:
            raise BadInput("Battery interval can be at most 120 months")
    else:
        interval = current["battery_interval_months"] if have else None
    if not kind:
        # No battery on this accessory: nothing to track.
        return {"battery_type": "", "battery_changed_on": None, "battery_interval_months": None}
    return {
        "battery_type": kind,
        "battery_changed_on": changed,
        "battery_interval_months": interval if interval is not None else DEFAULT_MONTHS,
    }


def status(row, today: date) -> dict | None:
    """Battery state for an accessory row/dict, or None when no battery is tracked."""
    kind = row["battery_type"] or ""
    if not kind:
        return None
    interval = row["battery_interval_months"] or DEFAULT_MONTHS
    changed = row["battery_changed_on"]
    result = {
        "type": kind,
        "changed_on": changed,
        "interval_months": interval,
        "next_due": None,
        "days_until": None,
        "state": "unknown",
        "due": False,
        "text": "Set the date it was last changed",
    }
    if not changed:
        return result
    try:
        due_on = add_months(date.fromisoformat(changed), interval)
    except ValueError:
        return result
    days = (due_on - today).days
    result.update(next_due=due_on.isoformat(), days_until=days)
    if days <= 0:
        result.update(state="due", due=True, text="Due today" if days == 0 else f"Overdue by {_span(-days)}")
    elif days <= 30:
        result.update(state="soon", text=f"Due in {_span(days)}")
    else:
        result.update(state="ok", text=f"Next change {due_on.isoformat()}")
    return result


def _span(days: int) -> str:
    if days >= 60:
        return f"{round(days / 30.4)} months"
    return f"{days} day{'s' if days != 1 else ''}"


def history(conn: sqlite3.Connection, accessory_id: int) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT id, changed_on, battery_type, notes FROM battery_changes WHERE accessory_id = ? ORDER BY changed_on DESC, id DESC",
            (accessory_id,),
        )
    ]


def record_change(conn: sqlite3.Connection, accessory_id: int, data: dict, today: str) -> None:
    row = conn.execute("SELECT * FROM accessories WHERE id = ?", (accessory_id,)).fetchone()
    if row is None:
        raise NotFound("Accessory not found")
    kind = clean_type(data.get("battery_type")) or row["battery_type"]
    if not kind:
        raise BadInput("Pick a battery type first")
    changed_on = parse_date(data.get("changed_on"), "Date changed") or today
    notes = clean_text(data.get("notes"), "Notes", 500)
    interval = row["battery_interval_months"] or DEFAULT_MONTHS
    now = utcnow_iso()
    with transaction(conn):
        conn.execute(
            "INSERT INTO battery_changes (accessory_id, changed_on, battery_type, notes, created_at) VALUES (?, ?, ?, ?, ?)",
            (accessory_id, changed_on, kind, notes, now),
        )
        latest = conn.execute(
            "SELECT MAX(changed_on) FROM battery_changes WHERE accessory_id = ?", (accessory_id,)
        ).fetchone()[0]
        conn.execute(
            "UPDATE accessories SET battery_type = ?, battery_changed_on = ?, battery_interval_months = ?, updated_at = ? WHERE id = ?",
            (kind, latest, interval, now, accessory_id),
        )


def delete_change(conn: sqlite3.Connection, change_id: int) -> int:
    """Remove a history entry (a mis-tap) and point the last-changed date at the newest one left."""
    row = conn.execute("SELECT accessory_id, changed_on FROM battery_changes WHERE id = ?", (change_id,)).fetchone()
    if row is None:
        raise NotFound("Battery entry not found")
    accessory_id = row["accessory_id"]
    with transaction(conn):
        conn.execute("DELETE FROM battery_changes WHERE id = ?", (change_id,))
        latest = conn.execute(
            "SELECT MAX(changed_on) FROM battery_changes WHERE accessory_id = ?", (accessory_id,)
        ).fetchone()[0]
        if latest is not None:
            conn.execute(
                "UPDATE accessories SET battery_changed_on = ?, updated_at = ? WHERE id = ?",
                (latest, utcnow_iso(), accessory_id),
            )
        else:
            # Nothing left to count from; clear the date only if it was the removed entry's date.
            conn.execute(
                "UPDATE accessories SET battery_changed_on = NULL, updated_at = ? WHERE id = ? AND battery_changed_on = ?",
                (utcnow_iso(), accessory_id, row["changed_on"]),
            )
    return accessory_id


def due_items(conn: sqlite3.Connection, today: date) -> list[dict]:
    """Accessories whose battery is due, most overdue first."""
    out = []
    for row in conn.execute("SELECT * FROM accessories WHERE battery_type != '' ORDER BY id"):
        state = status(row, today)
        if state and state["due"]:
            label = " ".join(part for part in (row["make"], row["model"]) if part) or row["kind"] or "Accessory"
            gun = None
            if row["firearm_id"] is not None:
                found = conn.execute("SELECT make, model FROM firearms WHERE id = ?", (row["firearm_id"],)).fetchone()
                if found:
                    gun = " ".join(part for part in (found["make"], found["model"]) if part) or None
            out.append(
                {"id": row["id"], "label": label, "kind": row["kind"], "make": row["make"], "firearm": gun, **state}
            )
    out.sort(key=lambda item: item["days_until"])
    return out
