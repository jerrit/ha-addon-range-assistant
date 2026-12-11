"""Optional tracker tag (AirTag, Tile, other) on a bag, lock box, safe, firearm or wish item.

Only the tracker's name and type are stored. Apple does not expose AirTag
locations to Home Assistant, so the app can't show where a tag is; the UI
offers a button that opens the Find My app instead.
"""

from __future__ import annotations

from app.errors import BadInput
from app.validate import clean_text

TRACKER_TYPES = ("airtag", "tile", "other")


def tracker_columns(data: dict, partial: bool) -> dict:
    """Return tracker_name/tracker_type columns from a request body.

    Clearing the name clears the type. A name without a type is an AirTag.
    """
    if partial and "tracker_name" not in data and "tracker_type" not in data:
        return {}
    name = clean_text(data.get("tracker_name"), "Tracker name", 60)
    raw_type = data.get("tracker_type")
    if raw_type is None or raw_type == "":
        kind = ""
    elif isinstance(raw_type, str) and raw_type.strip().lower() in TRACKER_TYPES:
        kind = raw_type.strip().lower()
    else:
        raise BadInput("Tracker type must be AirTag, Tile or other")
    if not name:
        return {"tracker_name": "", "tracker_type": ""}
    return {"tracker_name": name, "tracker_type": kind or "airtag"}
