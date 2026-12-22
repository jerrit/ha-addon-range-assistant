"""All collection reads and writes.

Rounds since cleaning are rounds whose range day is strictly after the
latest cleaning. A time entered on either record is used. When neither
record has a time, same-day order follows created_at: rounds logged
before the cleaning do not count, and rounds logged after it do.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from app import batteries, features
from app.db import transaction, utcnow_iso
from app.errors import BadInput, Conflict, NotFound
from app.photos import is_singleton, kinds_for
from app.rounds import display_clock, happened_after, latest_event, local_now_naive
from app.trackers import tracker_columns
from app.validate import (
    cents_to_dollars,
    clean_text,
    dollars_to_cents,
    parse_clock,
    parse_date,
    parse_int,
)

# Column order is the backup format. Import rejects rows that don't match.
TABLES: dict[str, list[str]] = {
    "locations": ["id", "name", "sort_order", "created_at", "kind", "parent_location_id", "tracker_name", "tracker_type"],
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
        "cleaning_interval_days",
        "status",
        "quick_buttons",
        "prior_rounds",
        "prior_rounds_as_of",
        "prior_rounds_estimated",
        "prior_since_cleaning",
        "created_at",
        "updated_at",
        "tracker_name",
        "tracker_type",
        "is_loaner",
        "owner_name",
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
    "range_day_firearms": ["id", "range_day_id", "firearm_id", "rounds", "ammo_id"],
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
    "ammo": [
        "id",
        "caliber",
        "brand",
        "load",
        "cost_per_round_cents",
        "location_id",
        "low_stock_threshold",
        "notes",
        "created_at",
        "updated_at",
    ],
    "ammo_adjustments": ["id", "ammo_id", "delta", "reason", "notes", "created_at"],
    "firearm_status_history": [
        "id",
        "firearm_id",
        "status",
        "changed_on",
        "counterparty",
        "price_cents",
        "notes",
        "created_at",
    ],
    "accessories": [
        "id",
        "kind",
        "make",
        "model",
        "serial",
        "quantity",
        "purchase_date",
        "purchase_price_cents",
        "current_value_cents",
        "firearm_id",
        "notes",
        "created_at",
        "updated_at",
        "battery_type",
        "battery_changed_on",
        "battery_interval_months",
    ],
    "accessory_moves": [
        "id",
        "accessory_id",
        "from_firearm_id",
        "to_firearm_id",
        "from_label",
        "to_label",
        "moved_at",
        "notes",
    ],
}

TABLES.update(
    {
        "app_settings": ["id", "key", "value"],
        "magazines": ["id", "firearm_id", "capacity", "label", "count", "style", "baseplate", "created_at", "updated_at"],
        "parts": ["id", "firearm_id", "name", "interval_rounds", "notes", "created_at", "updated_at"],
        "part_installs": ["id", "part_id", "installed_on", "installed_at_rounds", "notes", "created_at"],
        "wishlist": [
            "id", "name", "kind", "make", "model", "caliber", "target_price_cents", "seen_price_cents", "priority",
            "sort_order", "notes", "status", "acquired_on", "acquired_as", "acquired_id", "created_at", "updated_at",
            "tracker_name", "tracker_type", "loaner_id",
        ],
        "battery_changes": ["id", "accessory_id", "changed_on", "battery_type", "notes", "created_at"],
        "recall_hits": [
            "id", "firearm_id", "source_id", "source_name", "url", "title", "snippet", "fingerprint", "first_seen",
            "status", "notified", "updated_at",
        ],
        "wishlist_links": [
            "id", "wish_id", "title", "url", "sort_order", "watch", "price_status", "price_cents", "price_currency",
            "in_stock", "low_cents", "checked_at", "fail_count", "problem_alerted", "price_note",
        ],
        "price_history": ["id", "link_id", "checked_at", "price_cents", "in_stock"],
        "price_alerts": ["id", "link_id", "kind", "message", "price_cents", "created_at", "seen"],
        "firearm_guides": ["id", "firearm_id", "title", "url", "sort_order", "created_at"],
        "range_sessions": ["id", "status", "started_at", "ended_at", "location", "range_day_id", "created_at", "plan_id"],
        "range_plans": ["id", "plan_date", "location", "goals", "notes", "range_day_id", "created_at", "updated_at"],
        "range_plan_guns": ["id", "plan_id", "firearm_id", "sort_order"],
        "range_plan_todos": ["id", "plan_id", "kind", "title", "detail", "source_key", "done", "sort_order", "created_at"],
        "range_plan_checks": ["id", "plan_id", "kind", "label", "firearm_id", "checked", "sort_order", "created_at"],
        "range_session_guns": ["id", "session_id", "firearm_id", "ammo_id", "sort_order"],
        "range_session_taps": ["id", "session_id", "firearm_id", "kind", "delta", "malfunction_type", "notes", "created_at"],
        "range_session_events": ["id", "session_id", "client_id", "kind", "tap_id", "target", "created_at"],
        "malfunctions": ["id", "range_day_id", "firearm_id", "malfunction_type", "notes", "created_at"],
        "firearm_notes": ["id", "firearm_id", "noted_on", "body", "created_at", "updated_at"],
        "round_adjustments": ["id", "firearm_id", "rounds", "happened_on", "happened_at", "time_explicit", "reason", "created_at", "updated_at"],
        "attention_dismissals": ["id", "firearm_id", "kind", "reasons", "until", "created_at"],
        "drills": ["id", "name", "notes", "shots", "par_ms", "max_score", "score_label", "best_by", "created_at", "updated_at"],
        "drill_runs": [
            "id", "client_id", "drill_key", "drill_id", "drill_name", "firearm_id", "range_day_id", "session_id", "time_ms",
            "shots_ms", "score", "max_score", "par_ms", "best_by", "distance", "notes", "run_at", "created_at",
        ],
    }
)

# Tables and columns added after the first backup format. Older zips that lack
# them still restore; the missing values get these defaults.
ADDED_TABLES = {
    "ammo",
    "ammo_adjustments",
    "firearm_status_history",
    "accessories",
    "accessory_moves",
    "app_settings",
    "magazines",
    "range_sessions",
    "range_session_guns",
    "range_session_taps",
    "range_session_events",
    "malfunctions",
    "firearm_notes",
    "round_adjustments",
    "parts",
    "part_installs",
    "wishlist",
    "wishlist_links",
    "firearm_guides",
    "battery_changes",
    "recall_hits",
    "attention_dismissals",
    "price_history",
    "price_alerts",
    "range_plans",
    "range_plan_guns",
    "range_plan_todos",
    "range_plan_checks",
    "drills",
    "drill_runs",
}
_TRACKER_DEFAULTS = {"tracker_name": "", "tracker_type": ""}
ADDED_COLUMNS: dict[str, dict] = {
    "range_day_firearms": {"ammo_id": None},
    "firearms": {
        "is_loaner": 0,
        "owner_name": "",
        "status": "owned",
        "quick_buttons": None,
        "prior_rounds": 0,
        "prior_rounds_as_of": None,
        "prior_rounds_estimated": 1,
        "prior_since_cleaning": None,
        "cleaning_interval_days": None,
        **_TRACKER_DEFAULTS,
    },
    "locations": {"kind": "other", "parent_location_id": None, **_TRACKER_DEFAULTS},
    "wishlist": {**_TRACKER_DEFAULTS, "loaner_id": None},
    "accessories": {"battery_type": "", "battery_changed_on": None, "battery_interval_months": None},
    "magazines": {"style": "auto", "baseplate": "auto"},
    "wishlist_links": {
        "watch": 0, "price_status": "", "price_cents": None, "price_currency": "", "in_stock": None, "low_cents": None,
        "checked_at": None, "fail_count": 0, "problem_alerted": "", "price_note": "",
    },
    "range_sessions": {"plan_id": None},
}

STATUSES = ("owned", "sold", "transferred", "lost", "stolen")
LOCATION_KINDS = ("safe", "lockbox", "cabinet", "vehicle", "bag", "holster", "other")

IMPORT_ORDER = [
    "locations",
    "ammo",
    "ammo_adjustments",
    "firearms",
    "firearm_serials",
    "range_days",
    "range_day_firearms",
    "cleanings",
    "licenses",
    "location_history",
    "photos",
    "firearm_status_history",
    "accessories",
    "accessory_moves",
    "app_settings",
    "magazines",
    "range_plans",
    "range_plan_guns",
    "range_plan_todos",
    "range_plan_checks",
    "range_sessions",
    "range_session_guns",
    "range_session_taps",
    "range_session_events",
    "malfunctions",
    "firearm_notes",
    "round_adjustments",
    "parts",
    "part_installs",
    "wishlist",
    "wishlist_links",
    "firearm_guides",
    "battery_changes",
    "recall_hits",
    "attention_dismissals",
    "price_history",
    "price_alerts",
    "drills",
    "drill_runs",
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
    """Lifetime includes rounds fired before tracking; rounds since cleaning don't,
    except an entered 'since last cleaning' estimate, used until the first logged cleaning."""
    base = conn.execute(
        "SELECT prior_rounds, prior_rounds_as_of, prior_rounds_estimated, prior_since_cleaning FROM firearms WHERE id = ?",
        (firearm_id,),
    ).fetchone()
    prior = int(base["prior_rounds"] or 0) if base else 0
    prior_since = base["prior_since_cleaning"] if base else None
    logged = int(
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
    adjustments = [
        {"date": row["happened_on"], "at": row["happened_at"], "explicit": bool(row["time_explicit"]), "created_at": row["created_at"], "rounds": int(row["rounds"])}
        for row in conn.execute(
            "SELECT happened_on, happened_at, time_explicit, created_at, rounds FROM round_adjustments WHERE firearm_id = ?",
            (firearm_id,),
        )
    ]
    adjusted = sum(item["rounds"] for item in adjustments)
    logged += adjusted
    latest_cleaning = latest_event(cleanings)
    if latest_cleaning is None:
        since = logged + int(prior_since or 0)
    else:
        since = sum(item["rounds"] for item in sessions + adjustments if happened_after(item, latest_cleaning))
    since = max(0, since)
    last_session = latest_event(sessions)
    # Days count from the latest cleaning; with none logged, from the first
    # time the gun was fired since tracking started.
    reference = latest_cleaning["at"] if latest_cleaning else None
    if reference is None:
        fired = [item["at"] for item in sessions + adjustments if item.get("rounds", 0) > 0 and item.get("at")]
        reference = min(fired) if fired else None
    days_since_cleaning = None
    if reference:
        try:
            days_since_cleaning = max(0, (date.fromisoformat(local_now_naive()[:10]) - date.fromisoformat(reference[:10])).days)
        except ValueError:
            days_since_cleaning = None
    return {
        "lifetime_rounds": prior + logged,
        "logged_rounds": logged,
        "adjusted_rounds": adjusted,
        "prior_rounds": prior,
        "prior_rounds_as_of": base["prior_rounds_as_of"] if base else None,
        "prior_rounds_estimated": bool(base["prior_rounds_estimated"]) if base else True,
        "prior_since_cleaning": prior_since,
        "lifetime_estimated": prior > 0 and (bool(base["prior_rounds_estimated"]) if base else True),
        "rounds_since_cleaning": since,
        "days_since_cleaning": days_since_cleaning,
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
    accessory_cents = conn.execute(
        "SELECT COALESCE(SUM(current_value_cents), 0) FROM accessories WHERE firearm_id = ?",
        (row["id"],),
    ).fetchone()[0]
    accessory_value = cents_to_dollars(int(accessory_cents)) or 0
    receipt_count = conn.execute(
        """
        SELECT COUNT(*) FROM photos
        WHERE owner_type = 'firearm' AND owner_id = ? AND kind = 'receipt'
        """,
        (row["id"],),
    ).fetchone()[0]
    maintenance_on = features.is_on(conn, "maintenance")
    due_info = _cleaning_due(interval, row["cleaning_interval_days"] if "cleaning_interval_days" in row.keys() else None, stats)
    if not maintenance_on:
        # Intervals stay stored; with Maintenance off nothing is ever "due".
        due_info = {"cleaning_due": False, "cleaning_due_by_rounds": False, "cleaning_due_by_days": False, "cleaning_due_reason": ""}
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
        "location_kind": row["location_kind"] if "location_kind" in row.keys() else None,
        "cleaning_interval": interval,
        "tracker_name": row["tracker_name"] if "tracker_name" in row.keys() else "",
        "tracker_type": row["tracker_type"] if "tracker_type" in row.keys() else "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "cover_photo_id": cover[0] if cover else None,
        "serial_photo_id": serial_photo[0] if serial_photo else None,
        "receipt_count": int(receipt_count),
        "status": row["status"] if "status" in row.keys() else "owned",
        "is_loaner": bool(row["is_loaner"]) if "is_loaner" in row.keys() else False,
        "owner_name": row["owner_name"] if "owner_name" in row.keys() else "",
        "loaner_label": loaner_label(row),
        "accessory_value": accessory_value,
        "total_value": (
            round((cents_to_dollars(row["current_value_cents"]) or 0) + accessory_value, 2)
            if row["current_value_cents"] is not None or accessory_value
            else None
        ),
        "cleaning_interval_days": row["cleaning_interval_days"] if "cleaning_interval_days" in row.keys() else None,
        **due_info,
        "parts_due": _parts_due_names(conn, row["id"], stats["lifetime_rounds"]) if maintenance_on else [],
        **stats,
    }


def _cleaning_due(interval: int | None, interval_days: int | None, stats: dict) -> dict:
    by_rounds = bool(interval) and stats["rounds_since_cleaning"] >= interval
    days = stats.get("days_since_cleaning")
    by_days = bool(interval_days) and days is not None and days >= interval_days
    reasons = []
    if by_rounds:
        reasons.append(f"{stats['rounds_since_cleaning']} rounds since cleaning")
    if by_days:
        reasons.append(f"{days} days since cleaning")
    return {"cleaning_due": by_rounds or by_days, "cleaning_due_by_rounds": by_rounds, "cleaning_due_by_days": by_days, "cleaning_due_reason": " · ".join(reasons)}


def _parts_due_names(conn: sqlite3.Connection, firearm_id: int, lifetime: int) -> list[str]:
    from app import maintenance

    return [part["name"] for part in maintenance.list_parts(conn, firearm_id, lifetime) if part["due"]]


def loaner_label(row) -> str:
    """'Loaner (Mike)' or 'Loaner'. Empty for a gun that is not a loaner."""
    try:
        if not row["is_loaner"]:
            return ""
        owner = (row["owner_name"] or "").strip()
    except (IndexError, KeyError):
        return ""
    return f"Loaner ({owner})" if owner else "Loaner"


def list_loaners(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT f.*, l.name AS location_name, l.kind AS location_kind
        FROM firearms f LEFT JOIN locations l ON l.id = f.location_id
        WHERE f.is_loaner = 1
        ORDER BY f.make COLLATE NOCASE, f.model COLLATE NOCASE, f.id
        """
    ).fetchall()
    return [_firearm_summary(conn, row, row["location_name"]) for row in rows]


def list_firearms(conn: sqlite3.Connection, status: str = "all") -> list[dict]:
    """status: 'all', 'owned', 'inactive' (anything not owned), or one status."""
    where = ""
    params: tuple = ()
    if status == "owned":
        where = "WHERE f.status = 'owned'"
    elif status == "inactive":
        where = "WHERE f.status != 'owned'"
    elif status in STATUSES:
        where = "WHERE f.status = ?"
        params = (status,)
    elif status != "all":
        raise BadInput("Unknown status filter")
    # Loaner guns are never part of the collection lists; they have their own list.
    where = f"{where} AND f.is_loaner = 0" if where else "WHERE f.is_loaner = 0"
    rows = conn.execute(
        f"""
        SELECT f.*, l.name AS location_name, l.kind AS location_kind
        FROM firearms f
        LEFT JOIN locations l ON l.id = f.location_id
        {where}
        ORDER BY f.make COLLATE NOCASE, f.model COLLATE NOCASE, f.id
        """,
        params,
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
        SELECT f.*, l.name AS location_name, l.kind AS location_kind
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
    data["status_history"] = status_history(conn, firearm_id)
    data["status_detail"] = data["status_history"][0] if data["status_history"] else None
    data["accessories"] = list_accessories(conn, firearm_id=firearm_id)
    from app import sessions  # sessions builds on this module

    data["magazines"] = sessions.list_magazines(conn, firearm_id)
    from app import maintenance

    data["parts"] = maintenance.list_parts(conn, firearm_id, data["lifetime_rounds"]) if features.is_on(conn, "maintenance") else []
    quick = sessions.firearm_quick_buttons(conn, firearm_id)
    data["quick_buttons"] = quick["buttons"]
    data["quick_buttons_custom"] = quick["custom"]
    data["malfunction_count"] = sessions.malfunction_totals(conn).get(firearm_id, 0)
    data["note_log"] = list_firearm_notes(conn, firearm_id)
    data["round_adjustments"] = list_round_adjustments(conn, firearm_id)
    from app import guides

    if features.is_on(conn, "cleaning_guides"):
        data.update(guides.firearm_guides(conn, firearm_id, data["make"], data["model"]))
    else:
        data.update({"guides": [], "suggestions": []})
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
    if not partial or "cleaning_interval_days" in data:
        if data.get("cleaning_interval_days") in (None, ""):
            columns["cleaning_interval_days"] = None
        else:
            columns["cleaning_interval_days"] = parse_int(data.get("cleaning_interval_days"), "Cleaning interval (days)", minimum=1)
    if not partial or "prior_rounds" in data:
        columns["prior_rounds"] = parse_int(data.get("prior_rounds") or 0, "Rounds fired before tracking", minimum=0)
    if not partial or "prior_rounds_as_of" in data:
        columns["prior_rounds_as_of"] = parse_date(data.get("prior_rounds_as_of"), "As of date")
    if not partial or "prior_rounds_estimated" in data:
        raw = data.get("prior_rounds_estimated", True)
        columns["prior_rounds_estimated"] = 0 if raw in (False, 0, "0", "false") else 1
    if not partial or "prior_since_cleaning" in data:
        raw = data.get("prior_since_cleaning")
        columns["prior_since_cleaning"] = None if raw in (None, "") else parse_int(raw, "Rounds since last cleaning", minimum=0)
    columns.update(tracker_columns(data, partial))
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
    # Ammo on hand is worked out from range_day_firearms, which cascades with the gun, so deleting
    # a gun with range history would put its fired rounds back in stock and empty its range days.
    used = conn.execute("SELECT COUNT(*) FROM range_day_firearms WHERE firearm_id = ?", (firearm_id,)).fetchone()[0]
    live = conn.execute(
        "SELECT COUNT(*) FROM range_session_guns sg JOIN range_sessions s ON s.id = sg.session_id WHERE sg.firearm_id = ? AND s.status = 'active'",
        (firearm_id,),
    ).fetchone()[0]
    if used or live:
        raise Conflict(
            "This firearm is on a range day or in the running session, so deleting it would lose that history "
            "and put its fired rounds back in your ammo count. Mark it sold or transferred instead, "
            "or remove it from those range days first."
        )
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
    note_ids = [row[0] for row in conn.execute("SELECT id FROM firearm_notes WHERE firearm_id = ?", (firearm_id,))]
    if note_ids:
        marks = ",".join("?" for _ in note_ids)
        names.extend(
            row[0]
            for row in conn.execute(f"SELECT filename FROM photos WHERE owner_type = 'note' AND owner_id IN ({marks})", note_ids)
        )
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
        if note_ids:
            marks = ",".join("?" for _ in note_ids)
            conn.execute(f"DELETE FROM photos WHERE owner_type = 'note' AND owner_id IN ({marks})", note_ids)
        conn.execute(
            "UPDATE licenses SET firearm_id = NULL, updated_at = ? WHERE firearm_id = ?",
            (now, firearm_id),
        )
        label = _firearm_label(conn, firearm_id)
        for item in conn.execute("SELECT id FROM accessories WHERE firearm_id = ?", (firearm_id,)).fetchall():
            conn.execute(
                """
                INSERT INTO accessory_moves (accessory_id, from_firearm_id, to_firearm_id, from_label, to_label, moved_at, notes)
                VALUES (?, ?, NULL, ?, '', ?, 'Firearm deleted')
                """,
                (item["id"], firearm_id, label, now[:10]),
            )
        conn.execute("UPDATE accessories SET firearm_id = NULL, updated_at = ? WHERE firearm_id = ?", (now, firearm_id))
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


def _require_cleaning(conn: sqlite3.Connection, cleaning_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM cleanings WHERE id = ?", (cleaning_id,)).fetchone()
    if row is None:
        raise NotFound("Cleaning not found")
    return row


def update_cleaning(conn: sqlite3.Connection, cleaning_id: int, data: dict) -> dict:
    row = _require_cleaning(conn, cleaning_id)
    cleaned_at, explicit = row["cleaned_at"], row["time_explicit"]
    if "cleaned_at" in data or "cleaned_time" in data:
        merged = dict(data)
        if "cleaned_at" not in merged:
            merged["cleaned_at"] = row["cleaned_at"][:10]
        if not merged.get("cleaned_at"):
            raise BadInput("Date is required")
        cleaned_at, explicit = _resolve_cleaned(merged)
    notes = clean_text(data["notes"], "Notes", 5000) if "notes" in data else row["notes"]
    with transaction(conn):
        conn.execute(
            "UPDATE cleanings SET cleaned_at = ?, time_explicit = ?, notes = ? WHERE id = ?",
            (cleaned_at, explicit, notes, cleaning_id),
        )
    return get_firearm(conn, row["firearm_id"])


def delete_cleaning(conn: sqlite3.Connection, cleaning_id: int) -> dict:
    row = _require_cleaning(conn, cleaning_id)
    with transaction(conn):
        conn.execute("DELETE FROM cleanings WHERE id = ?", (cleaning_id,))
    return get_firearm(conn, row["firearm_id"])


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
    elif owner_type == "note":
        if conn.execute("SELECT 1 FROM firearm_notes WHERE id = ?", (owner_id,)).fetchone() is None:
            raise NotFound("Note not found")
    elif owner_type == "wish":
        if conn.execute("SELECT 1 FROM wishlist WHERE id = ?", (owner_id,)).fetchone() is None:
            raise NotFound("Wish list item not found")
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
               (SELECT COUNT(*) FROM firearms f WHERE f.location_id = l.id AND f.status = 'owned' AND f.is_loaner = 0) AS gun_count,
               (SELECT COUNT(*) FROM ammo a WHERE a.location_id = l.id) AS ammo_count
        FROM locations l
        ORDER BY l.sort_order, l.name COLLATE NOCASE
        """
    ).fetchall()
    names = {row["id"]: row["name"] for row in rows}
    out = []
    for row in rows:
        item = dict(row)
        item["parent_name"] = names.get(row["parent_location_id"])
        out.append(item)
    return out


def _location_kind(value) -> str:
    kind = value or "other"
    if kind not in LOCATION_KINDS:
        raise BadInput("Kind must be safe, lock box, cabinet, vehicle, bag, holster, or other")
    return kind


def _location_parent(conn: sqlite3.Connection, value, location_id: int | None) -> int | None:
    if value in (None, ""):
        return None
    parent = parse_int(value, "Inside", minimum=1)
    if conn.execute("SELECT 1 FROM locations WHERE id = ?", (parent,)).fetchone() is None:
        raise BadInput("The containing location no longer exists")
    # Walk up from the parent; reaching this location would make a loop.
    seen, cursor = set(), parent
    while cursor is not None and cursor not in seen:
        if cursor == location_id:
            raise BadInput("A location can't sit inside itself")
        seen.add(cursor)
        row = conn.execute("SELECT parent_location_id FROM locations WHERE id = ?", (cursor,)).fetchone()
        cursor = row[0] if row else None
    return parent


def create_location(conn: sqlite3.Connection, data: dict) -> dict:
    name = clean_text(data.get("name"), "Name", 100, required=True)
    kind = _location_kind(data.get("kind"))
    parent = _location_parent(conn, data.get("parent_location_id"), None)
    tracker = tracker_columns(data, partial=False)
    try:
        with transaction(conn):
            sort = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM locations").fetchone()[0]
            cursor = conn.execute(
                "INSERT INTO locations (name, sort_order, created_at, kind, parent_location_id, tracker_name, tracker_type) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, sort, utcnow_iso(), kind, parent, tracker["tracker_name"], tracker["tracker_type"]),
            )
            location_id = int(cursor.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise BadInput("A location with that name already exists") from exc
    return next(item for item in list_locations(conn) if item["id"] == location_id)


def update_location(conn: sqlite3.Connection, location_id: int, data: dict) -> dict:
    current = conn.execute("SELECT * FROM locations WHERE id = ?", (location_id,)).fetchone()
    if current is None:
        raise NotFound("Location not found")
    name = clean_text(data.get("name"), "Name", 100, required=True) if "name" in data else current["name"]
    kind = _location_kind(data.get("kind")) if "kind" in data else current["kind"]
    parent = (
        _location_parent(conn, data.get("parent_location_id"), location_id)
        if "parent_location_id" in data
        else current["parent_location_id"]
    )
    tracker = tracker_columns(data, partial=True) or {
        "tracker_name": current["tracker_name"],
        "tracker_type": current["tracker_type"],
    }
    try:
        with transaction(conn):
            conn.execute(
                "UPDATE locations SET name = ?, kind = ?, parent_location_id = ?, tracker_name = ?, tracker_type = ? WHERE id = ?",
                (name, kind, parent, tracker["tracker_name"], tracker["tracker_type"], location_id),
            )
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
    ammo_used = conn.execute(
        "SELECT COUNT(*) FROM ammo WHERE location_id = ?",
        (location_id,),
    ).fetchone()[0]
    if ammo_used:
        raise Conflict("Move the ammo out of this location before deleting it")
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
        entry = {"firearm_id": firearm_id, "rounds": rounds}
        if "ammo_id" in item:
            raw_ammo = item.get("ammo_id")
            if raw_ammo in (None, ""):
                entry["ammo_id"] = None
            else:
                ammo_id = parse_int(raw_ammo, "Ammo", minimum=1)
                if conn.execute("SELECT 1 FROM ammo WHERE id = ?", (ammo_id,)).fetchone() is None:
                    raise BadInput("The selected ammo no longer exists")
                entry["ammo_id"] = ammo_id
        guns.append(entry)
    return guns


def _range_day_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    guns = conn.execute(
        """
        SELECT rdf.firearm_id, rdf.rounds, rdf.ammo_id, f.make, f.model, f.caliber, f.serial, f.is_loaner, f.owner_name,
               f.firearm_type,
               (SELECT id FROM photos WHERE owner_type = 'firearm' AND owner_id = f.id AND kind = 'gallery'
                ORDER BY id LIMIT 1) AS cover_photo_id,
               a.caliber AS ammo_caliber, a.brand AS ammo_brand, a.load AS ammo_load
        FROM range_day_firearms rdf
        JOIN firearms f ON f.id = rdf.firearm_id
        LEFT JOIN ammo a ON a.id = rdf.ammo_id
        WHERE rdf.range_day_id = ?
        ORDER BY f.make COLLATE NOCASE, f.model COLLATE NOCASE, f.id
        """,
        (row["id"],),
    ).fetchall()
    gun_rows = []
    for gun in guns:
        item = dict(gun)
        item["is_loaner"] = bool(item["is_loaner"])
        item["loaner_label"] = loaner_label(gun)
        item["ammo_label"] = (
            ammo_label({"caliber": item.pop("ammo_caliber"), "brand": item.pop("ammo_brand"), "load": item.pop("ammo_load")})
            if item["ammo_id"] is not None
            else None
        )
        item.pop("ammo_caliber", None)
        item.pop("ammo_brand", None)
        item.pop("ammo_load", None)
        item["malfunctions"] = [
            {"id": m["id"], "type": m["malfunction_type"], "notes": m["notes"]}
            for m in conn.execute(
                "SELECT id, malfunction_type, notes FROM malfunctions WHERE range_day_id = ? AND firearm_id = ? ORDER BY id",
                (row["id"], item["firearm_id"]),
            )
        ]
        gun_rows.append(item)
    photos = [photo for photo in list_photos(conn, "range_day", row["id"]) if photo["kind"] == "target"]
    explicit = bool(row["time_explicit"])
    session_row = conn.execute(
        "SELECT id, started_at, ended_at, location FROM range_sessions WHERE range_day_id = ? ORDER BY id DESC LIMIT 1",
        (row["id"],),
    ).fetchone()
    for item in gun_rows:
        item["lifetime_rounds"] = round_stats(conn, item["firearm_id"])["lifetime_rounds"]
        item["mags"] = (
            conn.execute(
                "SELECT COUNT(*) FROM range_session_taps WHERE session_id = ? AND firearm_id = ? AND kind = 'rounds' AND notes = 'source:mag'",
                (session_row["id"], item["firearm_id"]),
            ).fetchone()[0]
            if session_row
            else None
        )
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
        "total_malfunctions": sum(len(gun["malfunctions"]) for gun in gun_rows),
        "photos": photos,
        "session": dict(session_row) if session_row else None,
        "total_mags": sum(gun["mags"] or 0 for gun in gun_rows) if session_row else None,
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
        # No target photo: use the main photo of a gun shot that day, for the row thumbnail.
        gun_photo = None
        if cover is None:
            gun_photo = conn.execute(
                """
                SELECT p.id FROM range_day_firearms rdf
                JOIN photos p ON p.owner_type = 'firearm' AND p.owner_id = rdf.firearm_id AND p.kind = 'gallery'
                WHERE rdf.range_day_id = ?
                ORDER BY rdf.rounds DESC, rdf.id, p.id LIMIT 1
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
                "thumb_photo_id": cover[0] if cover else (gun_photo[0] if gun_photo else None),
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
    """Replace the day's gun rows. An entry without an ammo_id key keeps the ammo it had."""
    previous = {
        row["firearm_id"]: row["ammo_id"]
        for row in conn.execute(
            "SELECT firearm_id, ammo_id FROM range_day_firearms WHERE range_day_id = ?",
            (day_id,),
        )
    }
    conn.execute("DELETE FROM range_day_firearms WHERE range_day_id = ?", (day_id,))
    for gun in guns:
        ammo_id = gun["ammo_id"] if "ammo_id" in gun else previous.get(gun["firearm_id"])
        conn.execute(
            """
            INSERT INTO range_day_firearms (range_day_id, firearm_id, rounds, ammo_id)
            VALUES (?, ?, ?, ?)
            """,
            (day_id, gun["firearm_id"], gun["rounds"], ammo_id),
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


def create_range_day(conn: sqlite3.Connection, data: dict, also=None) -> dict:
    """Insert a range day. `also(day_id)` runs inside the same transaction."""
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
        if also is not None:
            also(day_id)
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
            kept = [gun["firearm_id"] for gun in guns]
            conn.execute(
                f"DELETE FROM malfunctions WHERE range_day_id = ? AND firearm_id NOT IN ({', '.join('?' for _ in kept) or 'NULL'})",
                (day_id, *kept),
            )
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


def dashboard(conn: sqlite3.Connection, today: date, window: int, apply_dismissals: bool = True) -> dict:
    everything = list_firearms(conn)
    firearms = [gun for gun in everything if gun["status"] == "owned"]
    # Rounds he fired in loaner guns count toward "rounds you fired", but loaners are not collection guns.
    loaners = list_loaners(conn) if features.is_on(conn, "loaners") else []
    loaner_rounds = sum(gun["lifetime_rounds"] for gun in list_loaners(conn))  # counted even when the feature is off: the rounds were fired
    due = [gun for gun in firearms if gun["cleaning_due"]]
    due.sort(key=lambda gun: gun["rounds_since_cleaning"], reverse=True)
    recent = list_range_days(conn)[:6]
    expiring = [
        item
        for item in list_licenses(conn, today, window)
        if item["expiring_soon"]
    ]
    expiring.sort(key=lambda item: item["days_until_expiration"] if item["days_until_expiration"] is not None else 99999)
    total_value = collection_value(conn)
    last = conn.execute("SELECT MAX(shot_date) FROM range_days").fetchone()[0]
    days_since = None
    if last:
        days_since = (today - date.fromisoformat(last)).days
    year = str(today.year)
    this_year = conn.execute(
        "SELECT COUNT(*) FROM range_days WHERE shot_date >= ? AND shot_date <= ?",
        (f"{year}-01-01", f"{year}-12-31"),
    ).fetchone()[0]
    on = features.states(conn)
    ammo = list_ammo(conn) if on["ammo"] else []
    all_licenses = list_licenses(conn, today, window)
    from app import recalls, wishlist

    due_batteries = batteries.due_items(conn, today) if on["batteries"] else []
    recall_hits = recalls.new_hits(conn) if on["recall_watch"] else []
    from app import price_watch

    price_alerts = price_watch.open_alerts(conn) if on["price_watch"] and on["wishlist"] else []
    # Home shows nothing from the wish list, so price alerts live on the Wish list page; only the count is kept for MQTT.
    attention = needs_attention(firearms, all_licenses, ammo, due_batteries, recall_hits)
    attention_hidden = 0
    if apply_dismissals:
        from app import attention as attention_marks

        attention, attention_hidden = attention_marks.apply(conn, attention, today)

    return {
        "needs_attention": attention,
        "attention_hidden": attention_hidden,
        "wishlist_count": wishlist.open_count(conn) if on["wishlist"] else 0,
        "batteries_due": len(due_batteries),
        "recalls_new": len([item for item in attention if item["type"] == "recall"]),
        "price_alerts": len(price_alerts),
        "ammo_on_hand": sum(max(0, line["on_hand"]) for line in ammo),
        "ammo_low_count": sum(1 for line in ammo if line["low_stock"]),
        "ammo_lot_count": len(ammo),
        "firearm_count": len(firearms),
        "total_value": total_value,
        "total_rounds": sum(gun["lifetime_rounds"] for gun in everything) + loaner_rounds,
        "loaners": loaners,
        "inactive_count": len(everything) - len(firearms),
        "days_since_range": days_since,
        "range_days_this_year": int(this_year),
        "rounds_this_year": int(
            conn.execute(
                """
                SELECT COALESCE(SUM(rdf.rounds), 0) FROM range_day_firearms rdf
                JOIN range_days d ON d.id = rdf.range_day_id
                WHERE d.shot_date BETWEEN ? AND ?
                """,
                (f"{year}-01-01", f"{year}-12-31"),
            ).fetchone()[0]
        ),
        "due_for_cleaning": due,
        "recent_range_days": recent,
        "expiring_licenses": expiring[:6],
    }


# --- Ammo inventory -------------------------------------------------------

AMMO_REASONS = {"initial", "purchase", "count", "adjust", "import"}


def ammo_label(row) -> str:
    parts = [row["caliber"], row["brand"], row["load"]]
    return " · ".join(part for part in parts if part) or "Ammo"


def _ammo_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    added = int(
        conn.execute(
            "SELECT COALESCE(SUM(delta), 0) FROM ammo_adjustments WHERE ammo_id = ?",
            (row["id"],),
        ).fetchone()[0]
    )
    used = int(
        conn.execute(
            "SELECT COALESCE(SUM(rounds), 0) FROM range_day_firearms WHERE ammo_id = ?",
            (row["id"],),
        ).fetchone()[0]
    )
    raw = added - used
    # Shown counts stop at zero. If more was logged than was ever added, the
    # count is probably off (not tracked closely); rounds still count per gun.
    on_hand = max(0, raw)
    threshold = row["low_stock_threshold"]
    location = None
    if row["location_id"] is not None:
        found = conn.execute("SELECT name FROM locations WHERE id = ?", (row["location_id"],)).fetchone()
        location = found["name"] if found else None
    cost = cents_to_dollars(row["cost_per_round_cents"])
    return {
        "id": row["id"],
        "caliber": row["caliber"],
        "brand": row["brand"],
        "load": row["load"],
        "label": ammo_label(row),
        "cost_per_round": cost,
        "location_id": row["location_id"],
        "location_name": location,
        "low_stock_threshold": threshold,
        "notes": row["notes"],
        "on_hand": on_hand,
        "on_hand_raw": raw,
        "count_may_be_off": raw < 0,
        "rounds_used": used,
        "low_stock": threshold is not None and on_hand <= threshold,
        "value": round(on_hand * cost, 2) if cost is not None and on_hand > 0 else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_ammo(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM ammo ORDER BY caliber COLLATE NOCASE, brand COLLATE NOCASE, load COLLATE NOCASE, id"
    ).fetchall()
    return [_ammo_dict(conn, row) for row in rows]


def _require_ammo(conn: sqlite3.Connection, ammo_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM ammo WHERE id = ?", (ammo_id,)).fetchone()
    if row is None:
        raise NotFound("Ammo not found")
    return row


def get_ammo(conn: sqlite3.Connection, ammo_id: int) -> dict:
    row = _require_ammo(conn, ammo_id)
    data = _ammo_dict(conn, row)
    data["adjustments"] = [
        dict(item)
        for item in conn.execute(
            "SELECT id, delta, reason, notes, created_at FROM ammo_adjustments WHERE ammo_id = ? ORDER BY created_at DESC, id DESC",
            (ammo_id,),
        )
    ]
    data["range_days"] = [
        {
            "range_day_id": item["range_day_id"],
            "shot_date": item["shot_date"],
            "location": item["location"],
            "rounds": item["rounds"],
            "firearm": " ".join(part for part in (item["make"], item["model"]) if part),
        }
        for item in conn.execute(
            """
            SELECT rdf.range_day_id, rdf.rounds, rd.shot_date, rd.location, f.make, f.model
            FROM range_day_firearms rdf
            JOIN range_days rd ON rd.id = rdf.range_day_id
            JOIN firearms f ON f.id = rdf.firearm_id
            WHERE rdf.ammo_id = ?
            ORDER BY rd.shot_at DESC, rdf.id DESC
            """,
            (ammo_id,),
        )
    ]
    return data


def _ammo_columns(conn: sqlite3.Connection, data: dict, partial: bool) -> dict:
    columns: dict = {}
    for key, label, limit in (("caliber", "Caliber", 80), ("brand", "Brand", 80), ("load", "Load", 120), ("notes", "Notes", 5000)):
        if not partial or key in data:
            columns[key] = clean_text(data.get(key), label, limit)
    if not partial or "cost_per_round" in data:
        columns["cost_per_round_cents"] = dollars_to_cents(data.get("cost_per_round"), "Cost per round")
    if not partial or "location_id" in data:
        columns["location_id"] = _optional_location(conn, data.get("location_id"))
    if not partial or "low_stock_threshold" in data:
        columns["low_stock_threshold"] = parse_int(
            data.get("low_stock_threshold"), "Low-stock threshold", minimum=0, required=False
        )
    return columns


def _add_adjustment(conn: sqlite3.Connection, ammo_id: int, delta: int, reason: str, notes: str) -> None:
    if delta == 0:
        return
    conn.execute(
        "INSERT INTO ammo_adjustments (ammo_id, delta, reason, notes, created_at) VALUES (?, ?, ?, ?, ?)",
        (ammo_id, delta, reason, notes, utcnow_iso()),
    )


def create_ammo(conn: sqlite3.Connection, data: dict) -> dict:
    columns = _ammo_columns(conn, data, partial=False)
    if not columns["caliber"] and not columns["brand"]:
        raise BadInput("Enter a caliber or a brand")
    quantity = parse_int(data.get("quantity", 0) or 0, "Quantity", minimum=0)
    now = utcnow_iso()
    columns["created_at"] = now
    columns["updated_at"] = now
    keys = list(columns)
    with transaction(conn):
        cursor = conn.execute(
            f"INSERT INTO ammo ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
            [columns[key] for key in keys],
        )
        ammo_id = int(cursor.lastrowid)
        _add_adjustment(conn, ammo_id, quantity, "initial", "")
    return get_ammo(conn, ammo_id)


def update_ammo(conn: sqlite3.Connection, ammo_id: int, data: dict) -> dict:
    current = _require_ammo(conn, ammo_id)
    columns = _ammo_columns(conn, data, partial=True)
    caliber = columns.get("caliber", current["caliber"])
    brand = columns.get("brand", current["brand"])
    if not caliber and not brand:
        raise BadInput("Enter a caliber or a brand")
    columns["updated_at"] = utcnow_iso()
    assignments = ", ".join(f"{key} = ?" for key in columns)
    with transaction(conn):
        conn.execute(
            f"UPDATE ammo SET {assignments} WHERE id = ?",
            [columns[key] for key in columns] + [ammo_id],
        )
    return get_ammo(conn, ammo_id)


def adjust_ammo(conn: sqlite3.Connection, ammo_id: int, data: dict) -> dict:
    """Add or remove rounds (`delta`), or record a physical count (`count`)."""
    _require_ammo(conn, ammo_id)
    notes = clean_text(data.get("notes"), "Notes", 500)
    if data.get("count") not in (None, ""):
        target = parse_int(data.get("count"), "Count", minimum=0)
        on_hand = _ammo_dict(conn, _require_ammo(conn, ammo_id))["on_hand_raw"]
        delta, reason = target - on_hand, "count"
    else:
        delta = parse_int(data.get("delta"), "Rounds", minimum=-10_000_000)
        reason = data.get("reason") or ("purchase" if delta > 0 else "adjust")
        if reason not in AMMO_REASONS:
            raise BadInput("Unknown adjustment reason")
    with transaction(conn):
        _add_adjustment(conn, ammo_id, delta, reason, notes)
    return get_ammo(conn, ammo_id)


def delete_ammo(conn: sqlite3.Connection, ammo_id: int) -> None:
    _require_ammo(conn, ammo_id)
    used = conn.execute("SELECT COUNT(*) FROM range_day_firearms WHERE ammo_id = ?", (ammo_id,)).fetchone()[0]
    if used:
        raise Conflict(
            "Range days use this ammo. Record a count of 0 instead, or remove it from those range days first."
        )
    with transaction(conn):
        conn.execute("DELETE FROM ammo WHERE id = ?", (ammo_id,))


def needs_attention(
    firearms: list[dict],
    licenses: list[dict],
    ammo: list[dict],
    batteries_due: list[dict] | None = None,
    recall_hits: list[dict] | None = None,
) -> list[dict]:
    """Records that are missing something or need action, most urgent first."""
    items: list[dict] = []
    for hit in recall_hits or []:
        items.append(
            {
                "type": "recall",
                "id": hit["id"],
                "firearm_id": hit["firearm_id"],
                "title": f"Possible recall: {hit['firearm']}",
                "subtitle": hit["title"],
                "source_name": hit["source_name"],
                "url": hit["url"],
                "urgent": ["Possible recall"],
                "missing": [],
                "rank": 0,
            }
        )
    for item in batteries_due or []:
        items.append(
            {
                "type": "battery",
                "id": item["id"],
                "title": f"{item['make'] or item['label']} battery due",
                "subtitle": " · ".join(part for part in (item["label"] if item["make"] else "", item["type"], item["firearm"] or "") if part),
                "urgent": [item["text"]],
                "missing": [],
                "rank": 0 if item["days_until"] < 0 else 1,
            }
        )
    for gun in firearms:
        urgent = []
        missing = []
        if gun["cleaning_due"]:
            urgent.append("Cleaning due")
        for name in gun.get("parts_due") or []:
            urgent.append(f"Replace {name}")
        if not gun["serial"]:
            missing.append("No serial")
        if not gun["cover_photo_id"]:
            missing.append("No photo")
        if not gun.get("receipt_count"):
            missing.append("No receipt")
        if urgent or missing:
            items.append(
                {
                    "type": "firearm",
                    "id": gun["id"],
                    "title": " ".join(part for part in (gun["make"], gun["model"]) if part) or "Firearm",
                    "subtitle": gun["caliber"] or "",
                    "cover_photo_id": gun["cover_photo_id"],
                    "firearm_type": gun.get("firearm_type") or "",
                    "urgent": urgent,
                    "missing": missing,
                    "rank": 0 if urgent else 2,
                }
            )
    for item in licenses:
        if not item["expiring_soon"]:
            continue
        days = item["days_until_expiration"]
        text = "Expired" if item["expired"] else f"Expires in {days} days"
        items.append(
            {
                "type": "license",
                "id": item["id"],
                "title": f"{item['doc_type']} {item['issuing_state']}".strip(),
                "subtitle": item["expiration_date"] or "",
                "urgent": [text],
                "missing": [],
                "rank": 0 if item["expired"] or (days is not None and days <= 30) else 1,
            }
        )
    for line in ammo:
        if line["low_stock"]:
            items.append(
                {
                    "type": "ammo",
                    "id": line["id"],
                    "title": line["label"],
                    "subtitle": f"{line['on_hand']} on hand",
                    "urgent": [f"Low stock: {line['on_hand']} left"],
                    "missing": [],
                    "rank": 1,
                }
            )
    items.sort(key=lambda entry: (entry["rank"], entry["title"].casefold()))
    return items


# --- Ownership status -----------------------------------------------------


def _firearm_label(conn: sqlite3.Connection, firearm_id: int | None) -> str:
    if firearm_id is None:
        return ""
    row = conn.execute("SELECT make, model FROM firearms WHERE id = ?", (firearm_id,)).fetchone()
    if row is None:
        return ""
    return " ".join(part for part in (row["make"], row["model"]) if part) or f"Firearm {firearm_id}"


def status_history(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM firearm_status_history WHERE firearm_id = ?
        ORDER BY COALESCE(changed_on, '') DESC, id DESC
        """,
        (firearm_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "status": row["status"],
            "changed_on": row["changed_on"],
            "counterparty": row["counterparty"],
            "price": cents_to_dollars(row["price_cents"]),
            "notes": row["notes"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def set_status(conn: sqlite3.Connection, firearm_id: int, data: dict, today: str) -> dict:
    _require_firearm(conn, firearm_id)
    status = data.get("status")
    if status not in STATUSES:
        raise BadInput("Status must be owned, sold, transferred, lost, or stolen")
    changed_on = parse_date(data.get("changed_on"), "Date") or today
    counterparty = clean_text(data.get("counterparty"), "Buyer or recipient", 200)
    price = dollars_to_cents(data.get("price"), "Price")
    notes = clean_text(data.get("notes"), "Notes", 5000)
    now = utcnow_iso()
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO firearm_status_history (firearm_id, status, changed_on, counterparty, price_cents, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (firearm_id, status, changed_on, counterparty, price, notes, now),
        )
        conn.execute("UPDATE firearms SET status = ?, updated_at = ? WHERE id = ?", (status, now, firearm_id))
    return get_firearm(conn, firearm_id)


def collection_value(conn: sqlite3.Connection) -> float:
    """Owned firearms plus accessories that are loose or on an owned firearm."""
    guns = conn.execute(
        "SELECT COALESCE(SUM(current_value_cents), 0) FROM firearms WHERE status = 'owned' AND is_loaner = 0"
    ).fetchone()[0]
    extras = conn.execute(
        """
        SELECT COALESCE(SUM(a.current_value_cents), 0)
        FROM accessories a
        LEFT JOIN firearms f ON f.id = a.firearm_id
        WHERE a.firearm_id IS NULL OR f.status = 'owned'
        """
    ).fetchone()[0]
    return round((int(guns) + int(extras)) / 100, 2)


# --- Accessories ----------------------------------------------------------


def _accessory_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "make": row["make"],
        "model": row["model"],
        "label": " ".join(part for part in (row["make"], row["model"]) if part) or row["kind"] or "Accessory",
        "serial": row["serial"],
        "quantity": row["quantity"],
        "purchase_date": row["purchase_date"],
        "purchase_price": cents_to_dollars(row["purchase_price_cents"]),
        "current_value": cents_to_dollars(row["current_value_cents"]),
        "firearm_id": row["firearm_id"],
        "firearm_label": _firearm_label(conn, row["firearm_id"]) or None,
        "notes": row["notes"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "battery_type": row["battery_type"],
        "battery_changed_on": row["battery_changed_on"],
        "battery_interval_months": row["battery_interval_months"],
        "battery": batteries.status(row, parse_today()) if features.is_on(conn, "batteries") else None,
        "battery_default_months": batteries.DEFAULT_MONTHS,
        "battery_kind": batteries.is_battery_kind(row["kind"]),
    }


def list_accessories(conn: sqlite3.Connection, firearm_id: int | None = None) -> list[dict]:
    if firearm_id is None:
        rows = conn.execute(
            "SELECT * FROM accessories ORDER BY kind COLLATE NOCASE, make COLLATE NOCASE, model COLLATE NOCASE, id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM accessories WHERE firearm_id = ? ORDER BY kind COLLATE NOCASE, make COLLATE NOCASE, id",
            (firearm_id,),
        ).fetchall()
    return [_accessory_dict(conn, row) for row in rows]


def _require_accessory(conn: sqlite3.Connection, accessory_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM accessories WHERE id = ?", (accessory_id,)).fetchone()
    if row is None:
        raise NotFound("Accessory not found")
    return row


def get_accessory(conn: sqlite3.Connection, accessory_id: int) -> dict:
    data = _accessory_dict(conn, _require_accessory(conn, accessory_id))
    data["moves"] = [
        dict(row)
        for row in conn.execute(
            "SELECT id, from_firearm_id, to_firearm_id, from_label, to_label, moved_at, notes FROM accessory_moves WHERE accessory_id = ? ORDER BY moved_at DESC, id DESC",
            (accessory_id,),
        )
    ]
    data["battery_history"] = batteries.history(conn, accessory_id)
    return data


def _accessory_columns(conn: sqlite3.Connection, data: dict, partial: bool) -> dict:
    columns: dict = {}
    for key, label, limit in (
        ("kind", "Kind", 60),
        ("make", "Make", 80),
        ("model", "Model", 120),
        ("serial", "Serial number", 120),
        ("notes", "Notes", 5000),
    ):
        if not partial or key in data:
            columns[key] = clean_text(data.get(key), label, limit)
    if not partial or "quantity" in data:
        columns["quantity"] = parse_int(data.get("quantity") or 1, "Quantity", minimum=1)
    if not partial or "purchase_date" in data:
        columns["purchase_date"] = parse_date(data.get("purchase_date"), "Purchase date")
    if not partial or "purchase_price" in data:
        columns["purchase_price_cents"] = dollars_to_cents(data.get("purchase_price"), "Purchase price")
    if not partial or "current_value" in data:
        columns["current_value_cents"] = dollars_to_cents(data.get("current_value"), "Current value")
    if not partial or "firearm_id" in data:
        if data.get("firearm_id") in (None, ""):
            columns["firearm_id"] = None
        else:
            firearm_id = parse_int(data.get("firearm_id"), "Firearm", minimum=1)
            _require_firearm(conn, firearm_id)
            columns["firearm_id"] = firearm_id
    return columns


def _record_accessory_move(conn, accessory_id: int, old_id, new_id, moved_at: str, notes: str) -> None:
    if old_id == new_id:
        return
    conn.execute(
        """
        INSERT INTO accessory_moves (accessory_id, from_firearm_id, to_firearm_id, from_label, to_label, moved_at, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (accessory_id, old_id, new_id, _firearm_label(conn, old_id), _firearm_label(conn, new_id), moved_at, notes),
    )


def create_accessory(conn: sqlite3.Connection, data: dict, today: str) -> dict:
    columns = _accessory_columns(conn, data, partial=False)
    if not (columns["kind"] or columns["make"] or columns["model"]):
        raise BadInput("Enter a kind, make, or model")
    columns.update(batteries.battery_columns(data, partial=False))
    now = utcnow_iso()
    columns["created_at"] = now
    columns["updated_at"] = now
    keys = list(columns)
    with transaction(conn):
        cursor = conn.execute(
            f"INSERT INTO accessories ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
            [columns[key] for key in keys],
        )
        accessory_id = int(cursor.lastrowid)
        if columns["firearm_id"] is not None:
            _record_accessory_move(conn, accessory_id, None, columns["firearm_id"], today, "")
        if columns["battery_type"] and columns["battery_changed_on"]:
            conn.execute(
                "INSERT INTO battery_changes (accessory_id, changed_on, battery_type, notes, created_at) VALUES (?, ?, ?, ?, ?)",
                (accessory_id, columns["battery_changed_on"], columns["battery_type"], "Starting point", now),
            )
    return get_accessory(conn, accessory_id)


def update_accessory(conn: sqlite3.Connection, accessory_id: int, data: dict, today: str) -> dict:
    current = _require_accessory(conn, accessory_id)
    columns = _accessory_columns(conn, data, partial=True)
    columns.update(batteries.battery_columns(data, partial=True, current=current))
    moved_at = parse_date(data.get("moved_at"), "Date moved") or today
    move_note = clean_text(data.get("move_note"), "Move note", 500)
    columns["updated_at"] = utcnow_iso()
    assignments = ", ".join(f"{key} = ?" for key in columns)
    with transaction(conn):
        conn.execute(
            f"UPDATE accessories SET {assignments} WHERE id = ?",
            [columns[key] for key in columns] + [accessory_id],
        )
        if "firearm_id" in columns:
            _record_accessory_move(conn, accessory_id, current["firearm_id"], columns["firearm_id"], moved_at, move_note)
    return get_accessory(conn, accessory_id)


def delete_accessory(conn: sqlite3.Connection, accessory_id: int) -> None:
    _require_accessory(conn, accessory_id)
    with transaction(conn):
        conn.execute("DELETE FROM accessories WHERE id = ?", (accessory_id,))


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
                values = [row[column] for column in columns]
                if table == "locations":
                    # A parent can have a higher id; link parents after every row exists.
                    values[columns.index("parent_location_id")] = None
                conn.execute(
                    f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                    values,
                )
        for row in payload.get("locations", []):
            if row.get("parent_location_id") is not None:
                conn.execute("UPDATE locations SET parent_location_id = ? WHERE id = ?", (row["parent_location_id"], row["id"]))


def local_today() -> str:
    return datetime.now().astimezone().date().isoformat()


def parse_today(value: str | None = None) -> date:
    raw = value or local_today()
    return date.fromisoformat(raw)


# --- dated notes per firearm -----------------------------------------------

def _note_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "firearm_id": row["firearm_id"],
        "noted_on": row["noted_on"],
        "body": row["body"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "photos": list_photos(conn, "note", row["id"]),
    }


def list_firearm_notes(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM firearm_notes WHERE firearm_id = ? ORDER BY noted_on DESC, id DESC", (firearm_id,)
    ).fetchall()
    return [_note_dict(conn, row) for row in rows]


def _require_note(conn: sqlite3.Connection, note_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM firearm_notes WHERE id = ?", (note_id,)).fetchone()
    if row is None:
        raise NotFound("Note not found")
    return row


def create_firearm_note(conn: sqlite3.Connection, firearm_id: int, data: dict, today: str) -> dict:
    _require_firearm(conn, firearm_id)
    noted_on = parse_date(data.get("noted_on"), "Date") or today
    body = clean_text(data.get("body"), "Note", 20000)
    if not body.strip():
        raise BadInput("Write something in the note")
    now = utcnow_iso()
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO firearm_notes (firearm_id, noted_on, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (firearm_id, noted_on, body, now, now),
        )
    return _note_dict(conn, _require_note(conn, int(cursor.lastrowid)))


def update_firearm_note(conn: sqlite3.Connection, note_id: int, data: dict) -> dict:
    current = _require_note(conn, note_id)
    noted_on = current["noted_on"]
    body = current["body"]
    if "noted_on" in data:
        noted_on = parse_date(data.get("noted_on"), "Date", required=True)
    if "body" in data:
        body = clean_text(data.get("body"), "Note", 20000)
        if not body.strip():
            raise BadInput("Write something in the note, or delete it")
    with transaction(conn):
        conn.execute(
            "UPDATE firearm_notes SET noted_on = ?, body = ?, updated_at = ? WHERE id = ?",
            (noted_on, body, utcnow_iso(), note_id),
        )
    return _note_dict(conn, _require_note(conn, note_id))


def delete_firearm_note(conn: sqlite3.Connection, note_id: int) -> list[str]:
    _require_note(conn, note_id)
    names = [row[0] for row in conn.execute("SELECT filename FROM photos WHERE owner_type = 'note' AND owner_id = ?", (note_id,))]
    with transaction(conn):
        conn.execute("DELETE FROM photos WHERE owner_type = 'note' AND owner_id = ?", (note_id,))
        conn.execute("DELETE FROM firearm_notes WHERE id = ?", (note_id,))
    return names


def note_search_text(conn: sqlite3.Connection) -> dict[int, str]:
    out: dict[int, str] = {}
    for row in conn.execute("SELECT firearm_id, body FROM firearm_notes"):
        out[row[0]] = (out.get(row[0], "") + " " + row[1]).strip()
    return out


# --- round-count adjustments ---------------------------------------------------
# A missed range day or a corrected total is stored as a dated +/- entry, never
# as an overwritten number, so the history stays auditable.

def _adjustment_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "firearm_id": row["firearm_id"],
        "rounds": row["rounds"],
        "happened_on": row["happened_on"],
        "happened_time": display_clock(row["happened_at"], bool(row["time_explicit"])),
        "reason": row["reason"],
        "created_at": row["created_at"],
    }


def list_round_adjustments(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM round_adjustments WHERE firearm_id = ? ORDER BY happened_at DESC, id DESC", (firearm_id,)
    ).fetchall()
    return [_adjustment_dict(row) for row in rows]


def _adjustment_when(data: dict, today: str, current: sqlite3.Row | None = None) -> tuple[str, str, int]:
    if current is not None and "happened_on" not in data and "happened_time" not in data:
        return current["happened_on"], current["happened_at"], int(current["time_explicit"])
    day = parse_date(data.get("happened_on"), "Date") or (current["happened_on"] if current is not None else today)
    clock = parse_clock(data.get("happened_time"), "Time")
    if clock:
        return day, f"{day}T{clock}", 1
    if day == today and current is None:
        now = local_now_naive()
        return day, now, 1
    return day, f"{day}T00:00:00", 0


def _check_lifetime(conn: sqlite3.Connection, firearm_id: int, change: int) -> None:
    if round_stats(conn, firearm_id)["lifetime_rounds"] + change < 0:
        raise BadInput("That would make lifetime rounds negative")


def create_round_adjustment(conn: sqlite3.Connection, firearm_id: int, data: dict, today: str) -> dict:
    _require_firearm(conn, firearm_id)
    if data.get("set_total") not in (None, ""):
        target = parse_int(data.get("set_total"), "Total", minimum=0)
        rounds = target - round_stats(conn, firearm_id)["lifetime_rounds"]
        if rounds == 0:
            raise BadInput("Lifetime rounds are already at that total")
        default_reason = f"Set total to {target:,}"
    else:
        try:
            rounds = int(str(data.get("rounds")).strip())
        except (TypeError, ValueError) as exc:
            raise BadInput("Rounds must be a whole number") from exc
        if rounds == 0 or abs(rounds) > 1_000_000:
            raise BadInput("Rounds must be a non-zero number")
        default_reason = ""
    _check_lifetime(conn, firearm_id, rounds)
    day, at, explicit = _adjustment_when(data, today)
    reason = clean_text(data.get("reason"), "Reason", 500) or default_reason
    now = utcnow_iso()
    with transaction(conn):
        cursor = conn.execute(
            """
            INSERT INTO round_adjustments (firearm_id, rounds, happened_on, happened_at, time_explicit, reason, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (firearm_id, rounds, day, at, explicit, reason, now, now),
        )
    return _adjustment_dict(conn.execute("SELECT * FROM round_adjustments WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _require_adjustment(conn: sqlite3.Connection, adjustment_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM round_adjustments WHERE id = ?", (adjustment_id,)).fetchone()
    if row is None:
        raise NotFound("Adjustment not found")
    return row


def update_round_adjustment(conn: sqlite3.Connection, adjustment_id: int, data: dict, today: str) -> dict:
    current = _require_adjustment(conn, adjustment_id)
    rounds = current["rounds"]
    if "rounds" in data:
        try:
            rounds = int(str(data.get("rounds")).strip())
        except (TypeError, ValueError) as exc:
            raise BadInput("Rounds must be a whole number") from exc
        if rounds == 0:
            raise BadInput("Rounds must be a non-zero number; delete the entry instead")
    _check_lifetime(conn, current["firearm_id"], rounds - current["rounds"])
    day, at, explicit = _adjustment_when(data, today, current)
    reason = clean_text(data.get("reason"), "Reason", 500) if "reason" in data else current["reason"]
    with transaction(conn):
        conn.execute(
            "UPDATE round_adjustments SET rounds = ?, happened_on = ?, happened_at = ?, time_explicit = ?, reason = ?, updated_at = ? WHERE id = ?",
            (rounds, day, at, explicit, reason, utcnow_iso(), adjustment_id),
        )
    return _adjustment_dict(_require_adjustment(conn, adjustment_id))


def delete_round_adjustment(conn: sqlite3.Connection, adjustment_id: int) -> None:
    current = _require_adjustment(conn, adjustment_id)
    _check_lifetime(conn, current["firearm_id"], -current["rounds"])
    with transaction(conn):
        conn.execute("DELETE FROM round_adjustments WHERE id = ?", (adjustment_id,))
