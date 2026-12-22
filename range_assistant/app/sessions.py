"""Range Mode: magazines, quick buttons, and live range sessions.

A session stores every tap as a row, so a reload or a locked phone never
loses anything. Totals are always summed from the taps. Ending a session
writes an ordinary range day (rounds per gun, the chosen ammo, and the
malfunctions); ammo on hand is derived from range-day rows, so editing or
deleting that range day later puts the rounds back automatically.
"""

from __future__ import annotations

import json
import re
import sqlite3

from app import drills
from app.db import transaction, utcnow_iso
from app.errors import BadInput, Conflict, NotFound
from app.mags import MAG_BASEPLATES, MAG_STYLES, gun_profile, resolve
from app.repository import (
    _firearm_label,
    _require_firearm,
    ammo_label,
    create_range_day,
    get_range_day,
    round_stats,
)
from app.rounds import local_now_naive
from app.validate import clean_text, parse_int

DEFAULT_QUICK_BUTTONS = [1, 5, 10, -1]
MALFUNCTION_TYPES = {
    "ftf": "Failure to feed",
    "fte": "Failure to eject",
    "double_feed": "Double feed",
    "light_strike": "Light strike",
    "other": "Other",
}


# --- magazines ---------------------------------------------------------------

def _mag_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "firearm_id": row["firearm_id"],
        "capacity": row["capacity"],
        "label": row["label"],
        "count": row["count"],
        "style": row["style"],
        "baseplate": row["baseplate"],
    }


def _gun_row(conn: sqlite3.Connection, firearm_id: int) -> dict:
    row = conn.execute("SELECT make, model, firearm_type, caliber FROM firearms WHERE id = ?", (firearm_id,)).fetchone()
    return dict(row) if row else {}


def mag_profile(conn: sqlite3.Connection, firearm_id: int) -> dict:
    mags = [dict(r) for r in conn.execute("SELECT capacity FROM magazines WHERE firearm_id = ?", (firearm_id,))]
    return gun_profile(_gun_row(conn, firearm_id), mags)


def _with_render(conn: sqlite3.Connection, firearm_id: int, items: list[dict]) -> list[dict]:
    profile = mag_profile(conn, firearm_id)
    for item in items:
        item["render"] = resolve(profile, item["capacity"], item["style"], item["baseplate"])
    return items


def list_magazines(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM magazines WHERE firearm_id = ? ORDER BY capacity, id", (firearm_id,)
    ).fetchall()
    return _with_render(conn, firearm_id, [_mag_dict(row) for row in rows])


def preview_magazine(conn: sqlite3.Connection, firearm_id: int, data: dict) -> dict:
    _require_firearm(conn, firearm_id)
    capacity = parse_int(data.get("capacity") or 1, "Capacity", minimum=1)
    style = data.get("style") or "auto"
    baseplate = data.get("baseplate") or "auto"
    if style not in MAG_STYLES or baseplate not in MAG_BASEPLATES:
        raise BadInput("Unknown magazine style")
    return resolve(mag_profile(conn, firearm_id), min(capacity, 200), style, baseplate)


def _mag_values(data: dict, current: sqlite3.Row | None) -> tuple:
    capacity = current["capacity"] if current is not None else None
    label = current["label"] if current is not None else ""
    count = current["count"] if current is not None else 1
    style = current["style"] if current is not None else "auto"
    baseplate = current["baseplate"] if current is not None else "auto"
    if "style" in data:
        style = data.get("style") or "auto"
        if style not in MAG_STYLES:
            raise BadInput("Unknown magazine style")
    if "baseplate" in data:
        baseplate = data.get("baseplate") or "auto"
        if baseplate not in MAG_BASEPLATES:
            raise BadInput("Unknown baseplate")
    if "capacity" in data or current is None:
        capacity = parse_int(data.get("capacity"), "Capacity", minimum=1)
        if capacity > 200:
            raise BadInput("Capacity must be 200 or less")
    if "label" in data:
        label = clean_text(data.get("label"), "Label", 60)
    if "count" in data:
        count = parse_int(data.get("count"), "Count", minimum=0)
        if count > 999:
            raise BadInput("Count must be 999 or less")
    return capacity, label, count, style, baseplate


def create_magazine(conn: sqlite3.Connection, firearm_id: int, data: dict) -> dict:
    _require_firearm(conn, firearm_id)
    capacity, label, count, style, baseplate = _mag_values(data, None)
    now = utcnow_iso()
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO magazines (firearm_id, capacity, label, count, style, baseplate, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (firearm_id, capacity, label, count, style, baseplate, now, now),
        )
    item = _mag_dict(conn.execute("SELECT * FROM magazines WHERE id = ?", (cursor.lastrowid,)).fetchone())
    return _with_render(conn, firearm_id, [item])[0]


def _require_mag(conn: sqlite3.Connection, mag_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM magazines WHERE id = ?", (mag_id,)).fetchone()
    if row is None:
        raise NotFound("Magazine not found")
    return row


def update_magazine(conn: sqlite3.Connection, mag_id: int, data: dict) -> dict:
    current = _require_mag(conn, mag_id)
    capacity, label, count, style, baseplate = _mag_values(data, current)
    with transaction(conn):
        conn.execute(
            "UPDATE magazines SET capacity = ?, label = ?, count = ?, style = ?, baseplate = ?, updated_at = ? WHERE id = ?",
            (capacity, label, count, style, baseplate, utcnow_iso(), mag_id),
        )
    return _with_render(conn, current["firearm_id"], [_mag_dict(_require_mag(conn, mag_id))])[0]


def delete_magazine(conn: sqlite3.Connection, mag_id: int) -> None:
    _require_mag(conn, mag_id)
    with transaction(conn):
        conn.execute("DELETE FROM magazines WHERE id = ?", (mag_id,))


# --- quick buttons -----------------------------------------------------------

def _parse_buttons(raw) -> list[int]:
    if not isinstance(raw, list) or not raw:
        raise BadInput("Quick buttons must be a list of numbers, like 1, 5, 10, -1")
    if len(raw) > 8:
        raise BadInput("Use 8 quick buttons or fewer")
    out: list[int] = []
    for value in raw:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise BadInput("Quick buttons must be whole numbers") from exc
        if number == 0 or abs(number) > 500:
            raise BadInput("Quick buttons must be between -500 and 500, and not 0")
        if number not in out:
            out.append(number)
    return out


def _decode_buttons(text: str | None) -> list[int] | None:
    if not text:
        return None
    try:
        return _parse_buttons(json.loads(text))
    except (ValueError, BadInput):
        return None


def global_quick_buttons(conn: sqlite3.Connection) -> list[int]:
    row = conn.execute("SELECT value FROM app_settings WHERE key = 'quick_buttons'").fetchone()
    return _decode_buttons(row["value"] if row else None) or list(DEFAULT_QUICK_BUTTONS)


def set_global_quick_buttons(conn: sqlite3.Connection, raw) -> list[int]:
    buttons = list(DEFAULT_QUICK_BUTTONS) if raw is None else _parse_buttons(raw)
    with transaction(conn):
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('quick_buttons', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(buttons),),
        )
    return buttons


def firearm_quick_buttons(conn: sqlite3.Connection, firearm_id: int) -> dict:
    row = _require_firearm(conn, firearm_id)
    own = _decode_buttons(row["quick_buttons"])
    return {"buttons": own or global_quick_buttons(conn), "custom": own is not None}


def set_firearm_quick_buttons(conn: sqlite3.Connection, firearm_id: int, raw) -> dict:
    _require_firearm(conn, firearm_id)
    value = None if raw is None else json.dumps(_parse_buttons(raw))
    with transaction(conn):
        conn.execute("UPDATE firearms SET quick_buttons = ? WHERE id = ?", (value, firearm_id))
    return firearm_quick_buttons(conn, firearm_id)


# --- sessions ----------------------------------------------------------------

def _require_session(conn: sqlite3.Connection, session_id: int, active: bool = True) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM range_sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise NotFound("Range session not found")
    if active and row["status"] != "active":
        raise Conflict("This range session has already ended")
    return row


def _optional_ammo(conn: sqlite3.Connection, raw) -> int | None:
    if raw in (None, ""):
        return None
    ammo_id = parse_int(raw, "Ammo", minimum=1)
    if conn.execute("SELECT 1 FROM ammo WHERE id = ?", (ammo_id,)).fetchone() is None:
        raise BadInput("The selected ammo no longer exists")
    return ammo_id


_CLIENT_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def _client_id(raw) -> str | None:
    """An optional client-made event id (a UUID). It makes a retried request a no-op."""
    if raw in (None, ""):
        return None
    if not isinstance(raw, str) or not _CLIENT_ID.match(raw):
        raise BadInput("The event id is not valid")
    return raw


def _event(conn: sqlite3.Connection, client_id: str | None) -> sqlite3.Row | None:
    if not client_id:
        return None
    return conn.execute("SELECT * FROM range_session_events WHERE client_id = ?", (client_id,)).fetchone()


def _seen_event(conn: sqlite3.Connection, session_id: int, client_id: str | None) -> sqlite3.Row | None:
    """The stored event for this id, if the request is a retry. An id that belongs to another session is refused."""
    row = _event(conn, client_id)
    if row is not None and row["session_id"] != session_id:
        raise Conflict("That event id belongs to a different session")
    return row


def _record_event(conn: sqlite3.Connection, session_id: int, client_id: str | None, kind: str, tap_id: int | None = None, target: str = "") -> None:
    if client_id:
        conn.execute(
            "INSERT OR IGNORE INTO range_session_events (session_id, client_id, kind, tap_id, target, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, client_id, kind, tap_id, target, utcnow_iso()),
        )


def _delete_tap(conn: sqlite3.Connection, tap_id: int) -> None:
    """Remove a tap row. Row ids can be reused by SQLite, so the event that pointed at it forgets the id."""
    conn.execute("UPDATE range_session_events SET tap_id = NULL WHERE tap_id = ?", (tap_id,))
    conn.execute("DELETE FROM range_session_taps WHERE id = ?", (tap_id,))


def active_session_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM range_sessions WHERE status = 'active' ORDER BY id DESC LIMIT 1").fetchone()
    return row["id"] if row else None


def _ammo_on_hand(conn: sqlite3.Connection, ammo_id: int) -> int:
    added = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM ammo_adjustments WHERE ammo_id = ?", (ammo_id,)).fetchone()[0]
    used = conn.execute("SELECT COALESCE(SUM(rounds), 0) FROM range_day_firearms WHERE ammo_id = ?", (ammo_id,)).fetchone()[0]
    return int(added) - int(used)


def get_session(conn: sqlite3.Connection, session_id: int) -> dict:
    row = _require_session(conn, session_id, active=False)
    guns = []
    for gun in conn.execute(
        """
        SELECT sg.firearm_id, sg.ammo_id, f.make, f.model, f.caliber, f.is_loaner, f.owner_name, a.caliber AS ammo_caliber, a.brand AS ammo_brand, a.load AS ammo_load
        FROM range_session_guns sg
        JOIN firearms f ON f.id = sg.firearm_id
        LEFT JOIN ammo a ON a.id = sg.ammo_id
        WHERE sg.session_id = ?
        ORDER BY sg.sort_order, sg.id
        """,
        (session_id,),
    ):
        rounds = conn.execute(
            "SELECT COALESCE(SUM(delta), 0) FROM range_session_taps WHERE session_id = ? AND firearm_id = ? AND kind = 'rounds'",
            (session_id, gun["firearm_id"]),
        ).fetchone()[0]
        malfunctions = [
            {"id": tap["id"], "type": tap["malfunction_type"], "label": MALFUNCTION_TYPES.get(tap["malfunction_type"], "Other"), "notes": tap["notes"]}
            for tap in conn.execute(
                "SELECT * FROM range_session_taps WHERE session_id = ? AND firearm_id = ? AND kind = 'malfunction' ORDER BY id",
                (session_id, gun["firearm_id"]),
            )
        ]
        quick = firearm_quick_buttons(conn, gun["firearm_id"])
        stats = round_stats(conn, gun["firearm_id"])
        guns.append(
            {
                "firearm_id": gun["firearm_id"],
                "label": " ".join(part for part in (gun["make"], gun["model"]) if part) or "Firearm",
                "is_loaner": bool(gun["is_loaner"]),
                "owner_name": gun["owner_name"] or "",
                "loaner_label": (("Loaner (" + gun["owner_name"].strip() + ")") if (gun["owner_name"] or "").strip() else "Loaner") if gun["is_loaner"] else "",
                "caliber": gun["caliber"],
                "ammo_id": gun["ammo_id"],
                "ammo_label": ammo_label({"caliber": gun["ammo_caliber"], "brand": gun["ammo_brand"], "load": gun["ammo_load"]}) if gun["ammo_id"] else None,
                "ammo_on_hand": max(0, _ammo_on_hand(conn, gun["ammo_id"]) - int(rounds)) if gun["ammo_id"] else None,
                "ammo_count_off": bool(gun["ammo_id"]) and _ammo_on_hand(conn, gun["ammo_id"]) - int(rounds) < 0,
                "rounds": int(rounds),
                "malfunctions": malfunctions,
                "malfunction_count": len(malfunctions),
                "magazines": list_magazines(conn, gun["firearm_id"]),
                "quick_buttons": quick["buttons"],
                "lifetime_rounds": stats["lifetime_rounds"] + int(rounds),
            }
        )
    last = conn.execute(
        "SELECT * FROM range_session_taps WHERE session_id = ? ORDER BY id DESC LIMIT 1", (session_id,)
    ).fetchone()
    last_tap = None
    if last is not None:
        last_tap = {
            "id": last["id"],
            "firearm_id": last["firearm_id"],
            "kind": last["kind"],
            "delta": last["delta"],
            "label": _firearm_label(conn, last["firearm_id"]),
            "malfunction_type": last["malfunction_type"],
        }
    recent = [
        {
            "id": tap["id"],
            "client_id": tap["client_id"],
            "firearm_id": tap["firearm_id"],
            "kind": tap["kind"],
            "delta": tap["delta"],
            "malfunction_type": tap["malfunction_type"],
        }
        for tap in conn.execute(
            """
            SELECT t.*, e.client_id FROM range_session_taps t
            LEFT JOIN range_session_events e ON e.tap_id = t.id AND e.kind = 'tap'
            WHERE t.session_id = ? ORDER BY t.id DESC LIMIT 40
            """,
            (session_id,),
        )
    ]
    return {
        "id": row["id"],
        "status": row["status"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "location": row["location"],
        "range_day_id": row["range_day_id"],
        "plan_id": row["plan_id"],
        "plan": _session_plan(conn, row["plan_id"]),
        "guns": guns,
        "total_rounds": sum(gun["rounds"] for gun in guns),
        "total_malfunctions": sum(gun["malfunction_count"] for gun in guns),
        "tap_count": conn.execute("SELECT COUNT(*) FROM range_session_taps WHERE session_id = ?", (session_id,)).fetchone()[0],
        "last_tap": last_tap,
        "recent_taps": recent,
        "malfunction_types": MALFUNCTION_TYPES,
    }


def _parse_session_guns(conn: sqlite3.Connection, raw) -> list[tuple[int, int | None]]:
    if not isinstance(raw, list) or not raw:
        raise BadInput("Pick at least one firearm")
    out: list[tuple[int, int | None]] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, dict):
            firearm_id = parse_int(item.get("firearm_id"), "Firearm", minimum=1)
            ammo_id = _optional_ammo(conn, item.get("ammo_id"))
        else:
            firearm_id = parse_int(item, "Firearm", minimum=1)
            ammo_id = None
        if firearm_id in seen:
            continue
        seen.add(firearm_id)
        _require_firearm(conn, firearm_id)
        out.append((firearm_id, ammo_id))
    return out


def start_session(conn: sqlite3.Connection, data: dict) -> dict:
    if active_session_id(conn) is not None:
        raise Conflict("A range session is already running. Open it or end it first.")
    guns = _parse_session_guns(conn, data.get("guns"))
    location = clean_text(data.get("location"), "Range", 200)
    plan_id = parse_int(data.get("plan_id"), "Plan", minimum=1, required=False)
    if plan_id is not None and conn.execute("SELECT 1 FROM range_plans WHERE id = ?", (plan_id,)).fetchone() is None:
        raise BadInput("That range plan no longer exists")
    now = utcnow_iso()
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO range_sessions (status, started_at, location, created_at, plan_id) VALUES ('active', ?, ?, ?, ?)",
            (local_now_naive(), location, now, plan_id),
        )
        session_id = int(cursor.lastrowid)
        for order, (firearm_id, ammo_id) in enumerate(guns):
            conn.execute(
                "INSERT INTO range_session_guns (session_id, firearm_id, ammo_id, sort_order) VALUES (?, ?, ?, ?)",
                (session_id, firearm_id, ammo_id, order),
            )
    return get_session(conn, session_id)


def _require_session_gun(conn: sqlite3.Connection, session_id: int, firearm_id: int) -> None:
    if conn.execute(
        "SELECT 1 FROM range_session_guns WHERE session_id = ? AND firearm_id = ?", (session_id, firearm_id)
    ).fetchone() is None:
        raise BadInput("That firearm is not in this session")


def add_session_gun(conn: sqlite3.Connection, session_id: int, data: dict) -> dict:
    _require_session(conn, session_id)
    firearm_id = parse_int(data.get("firearm_id"), "Firearm", minimum=1)
    _require_firearm(conn, firearm_id)
    ammo_id = _optional_ammo(conn, data.get("ammo_id"))
    order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM range_session_guns WHERE session_id = ?", (session_id,)).fetchone()[0]
    with transaction(conn):
        conn.execute(
            "INSERT OR IGNORE INTO range_session_guns (session_id, firearm_id, ammo_id, sort_order) VALUES (?, ?, ?, ?)",
            (session_id, firearm_id, ammo_id, order),
        )
    return get_session(conn, session_id)


def update_session_gun(conn: sqlite3.Connection, session_id: int, firearm_id: int, data: dict) -> dict:
    _require_session(conn, session_id)
    _require_session_gun(conn, session_id, firearm_id)
    if "ammo_id" in data:
        ammo_id = _optional_ammo(conn, data.get("ammo_id"))
        with transaction(conn):
            conn.execute(
                "UPDATE range_session_guns SET ammo_id = ? WHERE session_id = ? AND firearm_id = ?",
                (ammo_id, session_id, firearm_id),
            )
    return get_session(conn, session_id)


def remove_session_gun(conn: sqlite3.Connection, session_id: int, firearm_id: int) -> dict:
    _require_session(conn, session_id)
    _require_session_gun(conn, session_id, firearm_id)
    with transaction(conn):
        conn.execute(
            "UPDATE range_session_events SET tap_id = NULL WHERE tap_id IN (SELECT id FROM range_session_taps WHERE session_id = ? AND firearm_id = ?)",
            (session_id, firearm_id),
        )
        conn.execute("DELETE FROM range_session_taps WHERE session_id = ? AND firearm_id = ?", (session_id, firearm_id))
        conn.execute("DELETE FROM range_session_guns WHERE session_id = ? AND firearm_id = ?", (session_id, firearm_id))
    return get_session(conn, session_id)


def add_tap(conn: sqlite3.Connection, session_id: int, data: dict) -> dict:
    """Add a tap. With a client_id the call is idempotent: a retry changes nothing and returns the session."""
    client_id = _client_id(data.get("client_id"))
    if _seen_event(conn, session_id, client_id) is not None:
        return get_session(conn, session_id)
    _require_session(conn, session_id)
    firearm_id = parse_int(data.get("firearm_id"), "Firearm", minimum=1)
    _require_session_gun(conn, session_id, firearm_id)
    kind = data.get("kind") or "rounds"
    now = utcnow_iso()
    if kind == "rounds":
        try:
            delta = int(data.get("delta"))
        except (TypeError, ValueError) as exc:
            raise BadInput("Rounds must be a whole number") from exc
        if delta == 0 or abs(delta) > 500:
            raise BadInput("Rounds per tap must be between -500 and 500")
        current = conn.execute(
            "SELECT COALESCE(SUM(delta), 0) FROM range_session_taps WHERE session_id = ? AND firearm_id = ? AND kind = 'rounds'",
            (session_id, firearm_id),
        ).fetchone()[0]
        if current + delta < 0:
            raise BadInput("Rounds can't go below zero")
        # A full-magazine tap is marked so a range day can say "6 mags".
        source = "source:mag" if data.get("source") == "mag" and delta > 0 else ""
        values = (session_id, firearm_id, "rounds", delta, "", source, now)
    elif kind == "malfunction":
        mtype = data.get("type") or "other"
        if mtype not in MALFUNCTION_TYPES:
            raise BadInput("Malfunction type must be ftf, fte, double_feed, light_strike, or other")
        notes = clean_text(data.get("notes"), "Note", 500)
        values = (session_id, firearm_id, "malfunction", 0, mtype, notes, now)
    else:
        raise BadInput("Tap kind must be rounds or malfunction")
    with transaction(conn):
        # An undo that arrived first (the phone sent them out of order) cancels this tap before it lands.
        cancelled = client_id and conn.execute(
            "SELECT 1 FROM range_session_events WHERE session_id = ? AND kind = 'undo' AND target = ?", (session_id, client_id)
        ).fetchone()
        if cancelled:
            _record_event(conn, session_id, client_id, "tap", None)
        else:
            cursor = conn.execute(
                "INSERT INTO range_session_taps (session_id, firearm_id, kind, delta, malfunction_type, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                values,
            )
            _record_event(conn, session_id, client_id, "tap", int(cursor.lastrowid))
    return get_session(conn, session_id)


def undo_tap(conn: sqlite3.Connection, session_id: int, data: dict | None = None) -> dict:
    """Remove a tap.

    With no body it removes the newest tap. A phone that may be offline names
    the tap instead: ``target`` is the client id it gave that tap, ``tap_id`` is
    a server row id. Naming a tap is idempotent and can arrive before the tap
    itself (the undo is remembered and the tap never lands).
    """
    data = data or {}
    client_id = _client_id(data.get("client_id"))
    if _seen_event(conn, session_id, client_id) is not None:
        return get_session(conn, session_id)
    _require_session(conn, session_id)
    target = _client_id(data.get("target"))
    tap_id = data.get("tap_id")
    if target:
        with transaction(conn):
            event = conn.execute(
                "SELECT * FROM range_session_events WHERE session_id = ? AND client_id = ? AND kind = 'tap'", (session_id, target)
            ).fetchone()
            if event is not None and event["tap_id"] is not None:
                _delete_tap(conn, event["tap_id"])
            # Always remembered, so a tap that shows up late is dropped instead of counted.
            _record_event(conn, session_id, client_id or f"undo-{target}", "undo", None, target)
        return get_session(conn, session_id)
    if tap_id is not None:
        tap_id = parse_int(tap_id, "Tap", minimum=1)
        with transaction(conn):
            row = conn.execute("SELECT id FROM range_session_taps WHERE id = ? AND session_id = ?", (tap_id, session_id)).fetchone()
            if row is not None:
                _delete_tap(conn, row["id"])
            _record_event(conn, session_id, client_id, "undo", None, "")
        return get_session(conn, session_id)
    last = conn.execute("SELECT id FROM range_session_taps WHERE session_id = ? ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
    if last is None:
        raise BadInput("Nothing to undo")
    with transaction(conn):
        _delete_tap(conn, last["id"])
        _record_event(conn, session_id, client_id, "undo", None, "")
    return get_session(conn, session_id)


def discard_session(conn: sqlite3.Connection, session_id: int) -> None:
    _require_session(conn, session_id)
    with transaction(conn):
        conn.execute("DELETE FROM range_sessions WHERE id = ?", (session_id,))


def end_session(conn: sqlite3.Connection, session_id: int, data: dict) -> dict:
    """Turn the session into a range day. Returns the new range day.

    With a client_id a retry (the first reply was lost) returns the same range day.
    """
    client_id = _client_id(data.get("client_id"))
    seen = _seen_event(conn, session_id, client_id)
    if seen is not None:
        done = conn.execute("SELECT range_day_id FROM range_sessions WHERE id = ?", (session_id,)).fetchone()
        if done is not None and done["range_day_id"]:
            return get_range_day(conn, done["range_day_id"])
    session = get_session(conn, session_id)
    if session["status"] != "active":
        raise Conflict("This range session has already ended")
    shooting = [gun for gun in session["guns"] if gun["rounds"] > 0 or gun["malfunction_count"]]
    if not shooting:
        raise BadInput("No rounds logged yet. Discard the session instead, or log some rounds.")
    started = session["started_at"]
    payload = {
        "shot_at": started,
        "location": data.get("location", session["location"]),
        "weather": data.get("weather", ""),
        "notes": data.get("notes", ""),
        "guns": [{"firearm_id": gun["firearm_id"], "rounds": gun["rounds"], "ammo_id": gun["ammo_id"]} for gun in shooting],
    }
    now = utcnow_iso()

    def finish(day_id: int) -> None:
        # Runs inside the range day's transaction: all of it lands, or none.
        for gun in shooting:
            for item in gun["malfunctions"]:
                conn.execute(
                    "INSERT INTO malfunctions (range_day_id, firearm_id, malfunction_type, notes, created_at) VALUES (?, ?, ?, ?, ?)",
                    (day_id, gun["firearm_id"], item["type"], item["notes"], now),
                )
        conn.execute(
            "UPDATE range_sessions SET status = 'ended', ended_at = ?, range_day_id = ? WHERE id = ? AND status = 'active'",
            (local_now_naive(), day_id, session_id),
        )
        # A session that started from a plan marks that plan as done and points it at the range day.
        conn.execute(
            "UPDATE range_plans SET range_day_id = ?, updated_at = ? WHERE id = (SELECT plan_id FROM range_sessions WHERE id = ?)",
            (day_id, now, session_id),
        )
        # Shot timer runs saved during the session belong to the range day too.
        drills.attach_session_runs(conn, session_id, day_id)
        _record_event(conn, session_id, client_id, "end")

    day = create_range_day(conn, payload, also=finish)
    return get_range_day(conn, day["id"])


def malfunction_totals(conn: sqlite3.Connection) -> dict[int, int]:
    """Lifetime malfunctions per firearm: saved range days plus the live session."""
    totals: dict[int, int] = {}
    for row in conn.execute("SELECT firearm_id, COUNT(*) FROM malfunctions GROUP BY firearm_id"):
        totals[row[0]] = int(row[1])
    for row in conn.execute(
        """
        SELECT t.firearm_id, COUNT(*) FROM range_session_taps t
        JOIN range_sessions s ON s.id = t.session_id
        WHERE s.status = 'active' AND t.kind = 'malfunction' GROUP BY t.firearm_id
        """
    ):
        totals[row[0]] = totals.get(row[0], 0) + int(row[1])
    return totals


def _session_plan(conn: sqlite3.Connection, plan_id: int | None) -> dict | None:
    """The plan a live session started from (goals, to-dos, checklist), for the panel under the gun tiles.
    Left out when there is no plan, the plan is gone, or the Range Guide feature is switched off."""
    if plan_id is None:
        return None
    from app import features, range_plans

    if not features.is_on(conn, "range_guide"):
        return None
    if conn.execute("SELECT 1 FROM range_plans WHERE id = ?", (plan_id,)).fetchone() is None:
        return None
    return range_plans.get_plan(conn, plan_id)


def set_session_plan_item(conn: sqlite3.Connection, session_id: int, kind: str, item_id: int, data: dict) -> dict:
    """Tick or untick one checklist item ("check") or to-do ("todo") on the session's plan.

    The value is absolute, so sending the same tick again (a retry after a lost reply) changes nothing.
    Returns the session, with the plan as it now stands.
    """
    from app import features, range_plans

    row = _require_session(conn, session_id, active=False)
    features.require(conn, "range_guide")
    plan_id = row["plan_id"]
    if plan_id is None:
        raise BadInput("This session has no plan")
    field = "checked" if kind == "check" else "done"
    value = data.get(field)
    if not isinstance(value, bool):
        raise BadInput(f"{field} must be true or false")
    if kind == "check":
        range_plans.update_check(conn, plan_id, item_id, {"checked": value})
    else:
        range_plans.update_todo(conn, plan_id, item_id, {"done": value})
    return get_session(conn, session_id)
