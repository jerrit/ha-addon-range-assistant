"""Optional features that can be switched off from the Features page.

Every feature defaults to on. A switch is stored as one row in app_settings
(key ``feature.<id>``, value ``1`` or ``0``), so there is no schema change and
the rows ride along in export and restore. Turning a feature off only hides it
and stops its background work; no data is ever deleted. A missing row means on,
so backups made before 1.8.0 restore with everything on.
"""
from __future__ import annotations

import re
import sqlite3

from app.errors import AppError, BadInput

PREFIX = "feature."

# (id, name, one-line description, group)
FEATURES: tuple[tuple[str, str, str, str], ...] = (
    ("wishlist", "Wish list", "Guns, optics and gear you want, with links and target prices.", "Collection"),
    ("price_watch", "Price watch", "A daily price check of wish-list links, with alerts when a price drops or a link stops working.", "Collection"),
    ("ammo", "Ammo tracking", "Inventory by caliber and load, low-stock alerts, and ammo used on range days.", "Collection"),
    ("batteries", "Optic and light batteries", "Battery type, last change and due reminders for red dots and lights.", "Collection"),
    ("trackers", "AirTag and tracker tags", "A tag name and a Find My shortcut on bags, lock boxes, safes and guns.", "Collection"),
    ("maintenance", "Maintenance and wear parts", "Cleaning intervals and due reminders, plus wear parts counted in rounds.", "Care and safety"),
    ("cleaning_guides", "Cleaning guides", "Saved links and suggestions for field-stripping and cleaning each gun.", "Care and safety"),
    ("recall_watch", "Recall watch", "A daily check of maker recall pages against the guns you own.", "Care and safety"),
    ("loaners", "Loaner guns", "Quick-add a buddy's gun in Range Mode and keep a small Loaners list. Its rounds still count.", "Range"),
    ("malfunctions", "Malfunction logging", "Log jams in Range Mode and see them in range summaries.", "Range"),
    ("range_guide", "Range Guide & planning", "A best-practices guide, drills, and planned range days with a packing checklist.", "Range"),
    ("shot_timer", "Shot timer and drills", "A start beep after a random delay, par beeps, drill scores and personal bests.", "Range"),
    ("weather", "Weather on range days", "Fill in range-day weather from Home Assistant.", "Range"),
    ("share_card", "Share card", "Make a picture of a range day to share.", "Range"),
    ("range_nudge", "Range nudge sensor", "A ready-made message sensor for a Home Assistant notification.", "Home Assistant and privacy"),
    ("privacy", "Privacy mode controls", "The switch that hides serials and values on screen. The app PIN is separate.", "Home Assistant and privacy"),
)
IDS = tuple(item[0] for item in FEATURES)
GROUPS = tuple(dict.fromkeys(item[3] for item in FEATURES))


class FeatureOff(AppError):
    def __init__(self, feature: str):
        name = next((item[1] for item in FEATURES if item[0] == feature), feature)
        super().__init__(f"{name} is turned off. You can turn it back on in More → Features.")


def states(conn: sqlite3.Connection) -> dict[str, bool]:
    """Every feature id mapped to on/off. Missing rows and unknown values mean on."""
    result = {key: True for key in IDS}
    for row in conn.execute("SELECT key, value FROM app_settings WHERE key LIKE ?", (PREFIX + "%",)):
        key = row[0][len(PREFIX):]
        if key in result:
            result[key] = str(row[1]) != "0"
    return result


def is_on(conn: sqlite3.Connection, feature: str) -> bool:
    if feature not in IDS:
        raise KeyError(feature)
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (PREFIX + feature,)).fetchone()
    return not (row is not None and str(row[0]) == "0")


def require(conn: sqlite3.Connection, feature: str) -> None:
    if not is_on(conn, feature):
        raise FeatureOff(feature)


def set_states(conn: sqlite3.Connection, changes: dict) -> dict[str, bool]:
    """Apply {id: bool}. Validates everything before writing anything."""
    if not isinstance(changes, dict) or not changes:
        raise BadInput("Send the features to change, for example {\"wishlist\": false}")
    clean: dict[str, bool] = {}
    for key, value in changes.items():
        if key not in IDS:
            raise BadInput(f"Unknown feature: {key}")
        if not isinstance(value, bool):
            raise BadInput(f"{key} must be true or false")
        clean[key] = value
    for key, value in clean.items():
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (PREFIX + key, "1" if value else "0"),
        )
    return states(conn)


def listing(conn: sqlite3.Connection) -> list[dict]:
    on = states(conn)
    return [
        {"id": key, "name": name, "description": text, "group": group, "enabled": on[key]}
        for key, name, text, group in FEATURES
    ]


# Which feature owns which API path. Reads of the shared lists (ammo list, weather,
# prefs) are handled inside their own routes so the rest of the app keeps working.
_GATES = (
    (re.compile(r"^/api/wishlist(/|$)"), "wishlist"),
    (re.compile(r"^/api/price-watch(/|$)"), "price_watch"),
    (re.compile(r"^/api/loaners(/|$)"), "loaners"),
    (re.compile(r"^/api/range-guide(/|$)"), "range_guide"),
    (re.compile(r"^/api/range-plans(/|$)"), "range_guide"),
    (re.compile(r"^/api/drills(/|$)"), "shot_timer"),
    (re.compile(r"^/api/drill-runs(/|$)"), "shot_timer"),
    (re.compile(r"^/api/firearms/\d+/drill-bests$"), "shot_timer"),
    (re.compile(r"^/api/recalls(/|$)"), "recall_watch"),
    (re.compile(r"^/api/accessories/\d+/battery-changed$"), "batteries"),
    (re.compile(r"^/api/battery-changes/"), "batteries"),
    (re.compile(r"^/api/ammo/"), "ammo"),
    (re.compile(r"^/api/guides/"), "cleaning_guides"),
    (re.compile(r"^/api/firearms/\d+/guides$"), "cleaning_guides"),
    (re.compile(r"^/api/firearms/\d+/parts$"), "maintenance"),
    (re.compile(r"^/api/parts/"), "maintenance"),
    (re.compile(r"^/api/part-installs/"), "maintenance"),
)


def gate_for(method: str, path: str) -> str | None:
    """The feature that must be on for this request, or None."""
    if path == "/api/ammo" and method.upper() != "GET":
        return "ammo"
    for pattern, feature in _GATES:
        if pattern.search(path):
            return feature
    return None
