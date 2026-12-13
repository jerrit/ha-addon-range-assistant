"""Planned range days: goals, drills and to-dos, and a packing checklist.

A plan is a future (or past) trip with a date, a range, guns, goals and notes. Each plan
gets a checklist seeded from the guide plus items for each planned gun. Range Mode looks
for today's plan, preselects its guns and links the session to it.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from app import range_guide
from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.validate import clean_text, parse_date, parse_int

TODO_KINDS = ("drill", "tip", "todo")


def _gun_name(row) -> str:
    name = " ".join(part for part in (row["make"], row["model"]) if part) or "Firearm"
    return f"{name} (loaner)" if row["is_loaner"] else name


def _require_plan(conn: sqlite3.Connection, plan_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM range_plans WHERE id = ?", (plan_id,)).fetchone()
    if row is None:
        raise NotFound("Range plan not found")
    return row


def _guns(conn: sqlite3.Connection, plan_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT g.firearm_id, f.make, f.model, f.caliber, f.firearm_type, f.is_loaner, f.owner_name,
               (SELECT id FROM photos WHERE owner_type = 'firearm' AND owner_id = f.id AND kind = 'gallery'
                ORDER BY id LIMIT 1) AS cover_photo_id
        FROM range_plan_guns g JOIN firearms f ON f.id = g.firearm_id
        WHERE g.plan_id = ? ORDER BY g.sort_order, g.id
        """,
        (plan_id,),
    ).fetchall()
    return [
        {
            "firearm_id": row["firearm_id"],
            "make": row["make"],
            "model": row["model"],
            "caliber": row["caliber"],
            "firearm_type": row["firearm_type"],
            "is_loaner": bool(row["is_loaner"]),
            "cover_photo_id": row["cover_photo_id"],
            "label": _gun_name(row),
        }
        for row in rows
    ]


def _todo(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "detail": row["detail"],
        "source_key": row["source_key"],
        "done": bool(row["done"]),
        "sort_order": row["sort_order"],
    }


def _check(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "label": row["label"],
        "firearm_id": row["firearm_id"],
        "checked": bool(row["checked"]),
        "sort_order": row["sort_order"],
    }


def get_plan(conn: sqlite3.Connection, plan_id: int) -> dict:
    row = _require_plan(conn, plan_id)
    todos = conn.execute("SELECT * FROM range_plan_todos WHERE plan_id = ? ORDER BY sort_order, id", (plan_id,)).fetchall()
    checks = conn.execute("SELECT * FROM range_plan_checks WHERE plan_id = ? ORDER BY sort_order, id", (plan_id,)).fetchall()
    return {
        "id": row["id"],
        "plan_date": row["plan_date"],
        "location": row["location"],
        "goals": row["goals"],
        "notes": row["notes"],
        "range_day_id": row["range_day_id"],
        "guns": _guns(conn, plan_id),
        "todos": [_todo(item) for item in todos],
        "checks": [_check(item) for item in checks],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_plans(conn: sqlite3.Connection, when: str, today: str) -> list[dict]:
    """when: upcoming (today and later, nearest first), past (earlier, newest first) or all."""
    if when not in ("upcoming", "past", "all"):
        raise BadInput("when must be upcoming, past or all")
    where, order = {
        "upcoming": ("plan_date >= ?", "plan_date, id"),
        "past": ("plan_date < ?", "plan_date DESC, id DESC"),
        "all": ("1 = 1", "plan_date DESC, id DESC"),
    }[when]
    args = () if when == "all" else (today,)
    rows = conn.execute(f"SELECT * FROM range_plans WHERE {where} ORDER BY {order}", args).fetchall()
    result = []
    for row in rows:
        counts = conn.execute(
            """
            SELECT (SELECT COUNT(*) FROM range_plan_guns WHERE plan_id = :p),
                   (SELECT COUNT(*) FROM range_plan_todos WHERE plan_id = :p),
                   (SELECT COUNT(*) FROM range_plan_todos WHERE plan_id = :p AND done = 1),
                   (SELECT COUNT(*) FROM range_plan_checks WHERE plan_id = :p),
                   (SELECT COUNT(*) FROM range_plan_checks WHERE plan_id = :p AND checked = 1)
            """,
            {"p": row["id"]},
        ).fetchone()
        result.append(
            {
                "id": row["id"],
                "plan_date": row["plan_date"],
                "location": row["location"],
                "goals": row["goals"],
                "range_day_id": row["range_day_id"],
                "gun_count": counts[0],
                "todo_count": counts[1],
                "todo_done": counts[2],
                "check_count": counts[3],
                "check_done": counts[4],
            }
        )
    return result


def _firearm_ids(conn: sqlite3.Connection, raw) -> list[int]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise BadInput("Guns must be a list")
    ids: list[int] = []
    for value in raw:
        firearm_id = parse_int(value, "Firearm", minimum=1)
        if conn.execute("SELECT 1 FROM firearms WHERE id = ?", (firearm_id,)).fetchone() is None:
            raise NotFound("Firearm not found")
        if firearm_id not in ids:
            ids.append(firearm_id)
    return ids


def _next_order(conn: sqlite3.Connection, table: str, plan_id: int) -> int:
    return conn.execute(f"SELECT COALESCE(MAX(sort_order), -1) + 1 FROM {table} WHERE plan_id = ?", (plan_id,)).fetchone()[0]


def _sync_guns(conn: sqlite3.Connection, plan_id: int, firearm_ids: list[int], now: str) -> None:
    """Make the plan's guns match, with a pack item and a load-mags item for each gun."""
    have = {row["firearm_id"] for row in conn.execute("SELECT firearm_id FROM range_plan_guns WHERE plan_id = ?", (plan_id,))}
    for gone in have - set(firearm_ids):
        conn.execute("DELETE FROM range_plan_guns WHERE plan_id = ? AND firearm_id = ?", (plan_id, gone))
        conn.execute("DELETE FROM range_plan_checks WHERE plan_id = ? AND firearm_id = ? AND kind IN ('gun','mags')", (plan_id, gone))
    for order, firearm_id in enumerate(firearm_ids):
        if firearm_id in have:
            conn.execute("UPDATE range_plan_guns SET sort_order = ? WHERE plan_id = ? AND firearm_id = ?", (order, plan_id, firearm_id))
            continue
        conn.execute("INSERT INTO range_plan_guns (plan_id, firearm_id, sort_order) VALUES (?, ?, ?)", (plan_id, firearm_id, order))
        gun = conn.execute("SELECT make, model, is_loaner FROM firearms WHERE id = ?", (firearm_id,)).fetchone()
        name = _gun_name(gun)
        for kind, label in (("gun", f"Pack {name}"), ("mags", f"Load mags for {name}")):
            conn.execute(
                "INSERT INTO range_plan_checks (plan_id, kind, label, firearm_id, checked, sort_order, created_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
                (plan_id, kind, label, firearm_id, _next_order(conn, "range_plan_checks", plan_id), now),
            )


def _fields(data: dict, partial: bool) -> dict:
    values: dict = {}
    if not partial or "plan_date" in data:
        values["plan_date"] = parse_date(data.get("plan_date"), "Date", required=True)
    if not partial or "location" in data:
        values["location"] = clean_text(data.get("location"), "Range", 200)
    if not partial or "goals" in data:
        values["goals"] = clean_text(data.get("goals"), "Goals", 2000)
    if not partial or "notes" in data:
        values["notes"] = clean_text(data.get("notes"), "Notes", 5000)
    return values


def create_plan(conn: sqlite3.Connection, data: dict) -> dict:
    values = _fields(data, partial=False)
    firearm_ids = _firearm_ids(conn, data.get("firearm_ids"))
    now = utcnow_iso()
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO range_plans (plan_date, location, goals, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (values["plan_date"], values["location"], values["goals"], values["notes"], now, now),
        )
        plan_id = int(cursor.lastrowid)
        for order, (key, label) in enumerate(range_guide.DEFAULT_CHECKLIST):
            conn.execute(
                "INSERT INTO range_plan_checks (plan_id, kind, label, checked, sort_order, created_at) VALUES (?, 'default', ?, 0, ?, ?)",
                (plan_id, label, order, now),
            )
        _sync_guns(conn, plan_id, firearm_ids, now)
    return get_plan(conn, plan_id)


def update_plan(conn: sqlite3.Connection, plan_id: int, data: dict) -> dict:
    _require_plan(conn, plan_id)
    values = _fields(data, partial=True)
    firearm_ids = _firearm_ids(conn, data["firearm_ids"]) if "firearm_ids" in data else None
    now = utcnow_iso()
    with transaction(conn):
        if values:
            sets = ", ".join(f"{column} = ?" for column in values)
            conn.execute(f"UPDATE range_plans SET {sets}, updated_at = ? WHERE id = ?", (*values.values(), now, plan_id))
        if firearm_ids is not None:
            _sync_guns(conn, plan_id, firearm_ids, now)
            conn.execute("UPDATE range_plans SET updated_at = ? WHERE id = ?", (now, plan_id))
    return get_plan(conn, plan_id)


def delete_plan(conn: sqlite3.Connection, plan_id: int) -> None:
    _require_plan(conn, plan_id)
    with transaction(conn):
        conn.execute("DELETE FROM range_plans WHERE id = ?", (plan_id,))


# --- to-dos (drills, tips, your own) ---------------------------------------

def add_todo(conn: sqlite3.Connection, plan_id: int, data: dict) -> dict:
    """Add a guide item by source_key, or a custom to-do by title. A guide item is added once per plan."""
    _require_plan(conn, plan_id)
    key = clean_text(data.get("source_key"), "Item", 80)
    if key:
        item = range_guide.find_item(key)
        if item is None or not item["plan"]:
            raise BadInput("That guide item cannot be added to a plan")
        existing = conn.execute("SELECT * FROM range_plan_todos WHERE plan_id = ? AND source_key = ?", (plan_id, key)).fetchone()
        if existing is not None:
            return {**_todo(existing), "already": True}
        kind, title = item["kind"], item["title"]
        detail = clean_text(data.get("detail"), "Detail", 2000) or (item["log"] and f"Log: {item['log']}") or ""
    else:
        kind = data.get("kind") or "todo"
        if kind not in TODO_KINDS:
            raise BadInput("Unknown to-do type")
        title = clean_text(data.get("title"), "To-do", 200, required=True)
        detail = clean_text(data.get("detail"), "Detail", 2000)
    now = utcnow_iso()
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO range_plan_todos (plan_id, kind, title, detail, source_key, done, sort_order, created_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (plan_id, kind, title, detail, key, _next_order(conn, "range_plan_todos", plan_id), now),
        )
        conn.execute("UPDATE range_plans SET updated_at = ? WHERE id = ?", (now, plan_id))
    return {**_todo(conn.execute("SELECT * FROM range_plan_todos WHERE id = ?", (cursor.lastrowid,)).fetchone()), "already": False}


def _require_todo(conn: sqlite3.Connection, plan_id: int, todo_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM range_plan_todos WHERE id = ? AND plan_id = ?", (todo_id, plan_id)).fetchone()
    if row is None:
        raise NotFound("To-do not found")
    return row


def update_todo(conn: sqlite3.Connection, plan_id: int, todo_id: int, data: dict) -> dict:
    row = _require_todo(conn, plan_id, todo_id)
    title = clean_text(data["title"], "To-do", 200, required=True) if "title" in data else row["title"]
    detail = clean_text(data["detail"], "Detail", 2000) if "detail" in data else row["detail"]
    done = row["done"]
    if "done" in data:
        if not isinstance(data["done"], bool):
            raise BadInput("done must be true or false")
        done = int(data["done"])
    with transaction(conn):
        conn.execute("UPDATE range_plan_todos SET title = ?, detail = ?, done = ? WHERE id = ?", (title, detail, done, todo_id))
    return _todo(_require_todo(conn, plan_id, todo_id))


def delete_todo(conn: sqlite3.Connection, plan_id: int, todo_id: int) -> None:
    _require_todo(conn, plan_id, todo_id)
    with transaction(conn):
        conn.execute("DELETE FROM range_plan_todos WHERE id = ?", (todo_id,))


# --- checklist ----------------------------------------------------------------

def add_check(conn: sqlite3.Connection, plan_id: int, data: dict) -> dict:
    _require_plan(conn, plan_id)
    label = clean_text(data.get("label"), "Item", 200, required=True)
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO range_plan_checks (plan_id, kind, label, checked, sort_order, created_at) VALUES (?, 'custom', ?, 0, ?, ?)",
            (plan_id, label, _next_order(conn, "range_plan_checks", plan_id), utcnow_iso()),
        )
    return _check(conn.execute("SELECT * FROM range_plan_checks WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _require_check(conn: sqlite3.Connection, plan_id: int, check_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM range_plan_checks WHERE id = ? AND plan_id = ?", (check_id, plan_id)).fetchone()
    if row is None:
        raise NotFound("Checklist item not found")
    return row


def update_check(conn: sqlite3.Connection, plan_id: int, check_id: int, data: dict) -> dict:
    row = _require_check(conn, plan_id, check_id)
    label = clean_text(data["label"], "Item", 200, required=True) if "label" in data else row["label"]
    checked = row["checked"]
    if "checked" in data:
        if not isinstance(data["checked"], bool):
            raise BadInput("checked must be true or false")
        checked = int(data["checked"])
    with transaction(conn):
        conn.execute("UPDATE range_plan_checks SET label = ?, checked = ? WHERE id = ?", (label, checked, check_id))
    return _check(_require_check(conn, plan_id, check_id))


def delete_check(conn: sqlite3.Connection, plan_id: int, check_id: int) -> None:
    _require_check(conn, plan_id, check_id)
    with transaction(conn):
        conn.execute("DELETE FROM range_plan_checks WHERE id = ?", (check_id,))


# --- Range Mode ---------------------------------------------------------------

def plan_for_today(conn: sqlite3.Connection, today: str) -> dict | None:
    """Today's plan, else the nearest one tomorrow. Plans already shot (linked to a range day) are skipped."""
    start = date.fromisoformat(parse_date(today, "Today", required=True))
    last = (start + timedelta(days=1)).isoformat()
    row = conn.execute(
        """
        SELECT id FROM range_plans
        WHERE range_day_id IS NULL AND plan_date >= ? AND plan_date <= ?
        ORDER BY plan_date, id LIMIT 1
        """,
        (start.isoformat(), last),
    ).fetchone()
    return get_plan(conn, row["id"]) if row else None
