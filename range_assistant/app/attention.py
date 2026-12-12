"""Clear or snooze a gun in Needs attention.

Clear hides the gun until something new comes up: the reasons it had when it
was cleared are remembered, and the row comes back as soon as it has a reason
that is not in that list. A reason that goes away (the gun was cleaned) is
dropped from the list, so the same reason coming back later shows again.

Snooze hides the gun, whatever its reasons, for SNOOZE_DAYS.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound

SNOOZE_DAYS = 30
ACTIONS = ("clear", "snooze")


def reasons(item: dict) -> list[str]:
    return sorted(set(item.get("urgent") or []) | set(item.get("missing") or []))


def _load(conn: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    return {row["firearm_id"]: row for row in conn.execute("SELECT * FROM attention_dismissals")}


def apply(conn: sqlite3.Connection, items: list[dict], today: date) -> tuple[list[dict], int]:
    """The items still to show, and how many gun rows are hidden. Tidies stale dismissals."""
    saved = _load(conn)
    if not saved:
        return items, 0
    today_iso = today.isoformat()
    current = {item["id"]: reasons(item) for item in items if item["type"] == "firearm"}
    deletes: list[int] = []
    updates: list[tuple[str, int]] = []
    hidden: set[int] = set()
    for firearm_id, row in saved.items():
        if row["kind"] == "snooze":
            if (row["until"] or "") > today_iso:
                if firearm_id in current:
                    hidden.add(firearm_id)
            else:
                deletes.append(firearm_id)
            continue
        now = set(current.get(firearm_id, []))
        try:
            cleared = set(json.loads(row["reasons"] or "[]"))
        except ValueError:
            cleared = set()
        kept = cleared & now
        if not kept:
            deletes.append(firearm_id)  # everything it was cleared for is resolved
            continue
        if kept != cleared:
            updates.append((json.dumps(sorted(kept)), firearm_id))
        if now <= kept:
            hidden.add(firearm_id)
    if deletes or updates:
        with transaction(conn):
            for firearm_id in deletes:
                conn.execute("DELETE FROM attention_dismissals WHERE firearm_id = ?", (firearm_id,))
            for value, firearm_id in updates:
                conn.execute("UPDATE attention_dismissals SET reasons = ? WHERE firearm_id = ?", (value, firearm_id))
    visible = [item for item in items if not (item["type"] == "firearm" and item["id"] in hidden)]
    return visible, len(hidden)


def dismiss(conn: sqlite3.Connection, firearm_id: int, action: str, items: list[dict], today: date) -> dict:
    if action not in ACTIONS:
        raise BadInput("Choose clear or snooze")
    item = next((entry for entry in items if entry["type"] == "firearm" and entry["id"] == firearm_id), None)
    if item is None:
        raise NotFound("That firearm doesn't need attention")
    until = (today + timedelta(days=SNOOZE_DAYS)).isoformat() if action == "snooze" else None
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO attention_dismissals (firearm_id, kind, reasons, until, created_at) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(firearm_id) DO UPDATE SET kind = excluded.kind, reasons = excluded.reasons,
              until = excluded.until, created_at = excluded.created_at
            """,
            (firearm_id, action, json.dumps(reasons(item)), until, utcnow_iso()),
        )
    return {"firearm_id": firearm_id, "action": action, "until": until}


def undo(conn: sqlite3.Connection, firearm_id: int) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM attention_dismissals WHERE firearm_id = ?", (firearm_id,))


def restore_all(conn: sqlite3.Connection) -> int:
    with transaction(conn):
        return conn.execute("DELETE FROM attention_dismissals").rowcount
