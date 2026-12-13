"""Wish list: things Jerrit wants, ranked by priority, with links and prices.

"Got it!" converts an item into a real firearm, accessory or ammo record with
the matching fields prefilled, then marks the wish acquired. Acquired items
stay in history (hidden by default) and can be reopened.
"""

from __future__ import annotations

import sqlite3

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.guides import clean_url
from app.trackers import tracker_columns
from app.validate import cents_to_dollars, clean_text, dollars_to_cents

KINDS = ("gun", "optic", "accessory", "ammo", "other")
PRIORITIES = ("must", "want", "someday")
_RANK = {name: index for index, name in enumerate(PRIORITIES)}
_ACCESSORY_WORDS = {
    "light": "Light", "magazine": "Magazine", "mag": "Magazine", "suppressor": "Suppressor", "silencer": "Suppressor",
    "sling": "Sling", "holster": "Holster", "grip": "Grip", "laser": "Laser",
}


def _link(row: sqlite3.Row) -> dict:
    from app import price_watch

    return {"id": row["id"], "title": row["title"], "url": row["url"], "sort_order": row["sort_order"], **price_watch.link_fields(row)}


def _with_history(conn: sqlite3.Connection, link: dict) -> dict:
    from app import price_watch

    if link["watch"] or link["price_status"]:
        link["history"] = price_watch.history(conn, link["id"])
    return link


def _wish(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    from app.repository import list_photos

    photos = list_photos(conn, "wish", row["id"])
    links = conn.execute("SELECT * FROM wishlist_links WHERE wish_id = ? ORDER BY sort_order, id", (row["id"],)).fetchall()
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "make": row["make"],
        "model": row["model"],
        "caliber": row["caliber"],
        "target_price": cents_to_dollars(row["target_price_cents"]),
        "seen_price": cents_to_dollars(row["seen_price_cents"]),
        "priority": row["priority"],
        "sort_order": row["sort_order"],
        "notes": row["notes"],
        "status": row["status"],
        "acquired_on": row["acquired_on"],
        "acquired_as": row["acquired_as"],
        "acquired_id": row["acquired_id"],
        "tracker_name": row["tracker_name"],
        "tracker_type": row["tracker_type"],
        "loaner_id": row["loaner_id"] if "loaner_id" in row.keys() else None,
        "links": [_with_history(conn, _link(item)) for item in links],
        "photo": photos[0] if photos else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _require(conn: sqlite3.Connection, wish_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM wishlist WHERE id = ?", (wish_id,)).fetchone()
    if row is None:
        raise NotFound("Wish list item not found")
    return row


def get_wish(conn: sqlite3.Connection, wish_id: int) -> dict:
    return _wish(conn, _require(conn, wish_id))


def list_wishes(conn: sqlite3.Connection, kind: str | None = None, include_acquired: bool = False) -> dict:
    """Open items sorted by priority then manual order; acquired ones only on request."""
    if kind and kind not in KINDS:
        raise BadInput("Unknown type")
    rows = conn.execute("SELECT * FROM wishlist ORDER BY id").fetchall()
    items = [_wish(conn, row) for row in rows]
    open_items = [item for item in items if item["status"] == "wanted" and (not kind or item["kind"] == kind)]
    open_items.sort(key=lambda item: (_RANK[item["priority"]], item["sort_order"], item["id"]))
    acquired = [item for item in items if item["status"] == "acquired" and (not kind or item["kind"] == kind)]
    acquired.sort(key=lambda item: (item["acquired_on"] or "", item["updated_at"]), reverse=True)
    return {
        "items": open_items,
        "acquired": acquired if include_acquired else [],
        "open_count": sum(1 for item in items if item["status"] == "wanted"),
        "acquired_count": len(acquired),
    }


def open_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM wishlist WHERE status = 'wanted'").fetchone()[0]


def _columns(data: dict, partial: bool) -> dict:
    columns: dict = {}
    if not partial or "name" in data:
        columns["name"] = clean_text(data.get("name"), "Name", 160)
    if not partial or "kind" in data:
        kind = (data.get("kind") or "gun") if isinstance(data.get("kind") or "gun", str) else ""
        if kind not in KINDS:
            raise BadInput("Choose a type: gun, optic, accessory, ammo or other")
        columns["kind"] = kind
    for key, label, limit in (("make", "Make", 80), ("model", "Model", 120), ("caliber", "Caliber", 80), ("notes", "Notes", 5000)):
        if not partial or key in data:
            columns[key] = clean_text(data.get(key), label, limit)
    if not partial or "target_price" in data:
        columns["target_price_cents"] = dollars_to_cents(data.get("target_price"), "Target price")
    if not partial or "seen_price" in data:
        columns["seen_price_cents"] = dollars_to_cents(data.get("seen_price"), "Seen price")
    if not partial or "priority" in data:
        priority = data.get("priority") or "want"
        if priority not in PRIORITIES:
            raise BadInput("Priority must be must have, want or someday")
        columns["priority"] = priority
    columns.update(tracker_columns(data, partial))
    return columns


def _next_order(conn: sqlite3.Connection, priority: str) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM wishlist WHERE priority = ? AND status = 'wanted'", (priority,)
    ).fetchone()[0]


def _clean_links(raw) -> list[tuple[str, str]]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise BadInput("Links must be a list")
    out = []
    for item in raw[:20]:
        if isinstance(item, str):
            item = {"url": item}
        if not isinstance(item, dict):
            raise BadInput("A link is invalid")
        if not str(item.get("url") or "").strip():
            continue
        out.append((clean_text(item.get("title"), "Link title", 120), clean_url(item.get("url"))))
    return out


def _replace_links(conn: sqlite3.Connection, wish_id: int, links: list[tuple[str, str]]) -> None:
    """Save the edited list. A link whose URL is unchanged keeps its row, so its price watch and history stay."""
    existing: dict[str, list[int]] = {}
    for row in conn.execute("SELECT id, url FROM wishlist_links WHERE wish_id = ? ORDER BY sort_order, id", (wish_id,)):
        existing.setdefault(row["url"], []).append(row["id"])
    kept: set[int] = set()
    for index, (title, url) in enumerate(links):
        ids = existing.get(url)
        if ids:
            link_id = ids.pop(0)
            kept.add(link_id)
            conn.execute("UPDATE wishlist_links SET title = ?, sort_order = ? WHERE id = ?", (title, index, link_id))
        else:
            conn.execute(
                "INSERT INTO wishlist_links (wish_id, title, url, sort_order) VALUES (?, ?, ?, ?)",
                (wish_id, title, url, index),
            )
    for ids in existing.values():
        for link_id in ids:
            conn.execute("DELETE FROM wishlist_links WHERE id = ?", (link_id,))


def create_wish(conn: sqlite3.Connection, data: dict) -> dict:
    columns = _columns(data, partial=False)
    if not columns["name"]:
        columns["name"] = " ".join(part for part in (columns["make"], columns["model"]) if part)
    if not columns["name"]:
        raise BadInput("Give it a name")
    links = _clean_links(data.get("links"))
    now = utcnow_iso()
    columns.update(created_at=now, updated_at=now, sort_order=_next_order(conn, columns["priority"]))
    keys = list(columns)
    with transaction(conn):
        cursor = conn.execute(
            f"INSERT INTO wishlist ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
            [columns[key] for key in keys],
        )
        wish_id = int(cursor.lastrowid)
        _replace_links(conn, wish_id, links)
    return get_wish(conn, wish_id)


def update_wish(conn: sqlite3.Connection, wish_id: int, data: dict) -> dict:
    current = _require(conn, wish_id)
    columns = _columns(data, partial=True)
    if "name" in columns and not columns["name"]:
        raise BadInput("Give it a name")
    links = _clean_links(data.get("links")) if "links" in data else None
    if "priority" in columns and columns["priority"] != current["priority"]:
        columns["sort_order"] = _next_order(conn, columns["priority"])
    columns["updated_at"] = utcnow_iso()
    assignments = ", ".join(f"{key} = ?" for key in columns)
    with transaction(conn):
        conn.execute(f"UPDATE wishlist SET {assignments} WHERE id = ?", [columns[key] for key in columns] + [wish_id])
        if links is not None:
            _replace_links(conn, wish_id, links)
    return get_wish(conn, wish_id)


def delete_wish(conn: sqlite3.Connection, wish_id: int) -> list[str]:
    _require(conn, wish_id)
    names = [row[0] for row in conn.execute("SELECT filename FROM photos WHERE owner_type = 'wish' AND owner_id = ?", (wish_id,))]
    with transaction(conn):
        conn.execute("DELETE FROM photos WHERE owner_type = 'wish' AND owner_id = ?", (wish_id,))
        conn.execute("DELETE FROM wishlist_links WHERE wish_id = ?", (wish_id,))
        conn.execute("DELETE FROM wishlist WHERE id = ?", (wish_id,))
    return names


def move_wish(conn: sqlite3.Connection, wish_id: int, direction: str) -> dict:
    """Nudge an open item up or down among items with the same priority."""
    row = _require(conn, wish_id)
    if direction not in ("up", "down"):
        raise BadInput("Direction must be up or down")
    ids = [
        item["id"]
        for item in conn.execute(
            "SELECT id FROM wishlist WHERE priority = ? AND status = 'wanted' ORDER BY sort_order, id", (row["priority"],)
        )
    ]
    if wish_id in ids:
        index = ids.index(wish_id)
        swap = index - 1 if direction == "up" else index + 1
        if 0 <= swap < len(ids):
            ids[index], ids[swap] = ids[swap], ids[index]
        with transaction(conn):
            for position, item_id in enumerate(ids):
                conn.execute("UPDATE wishlist SET sort_order = ? WHERE id = ?", (position, item_id))
    return get_wish(conn, wish_id)


def _accessory_kind(wish: dict) -> str:
    if wish["kind"] == "optic":
        return "Optic"
    tokens = set(f"{wish['name']} {wish['model']}".lower().replace("-", " ").split())
    for word, kind in _ACCESSORY_WORDS.items():
        if word in tokens or word + "s" in tokens:
            return kind
    return "Other"


def got_it(conn: sqlite3.Connection, wish_id: int, today: str) -> dict:
    """Create the real record (prefilled), mark the wish acquired, return where to finish editing it."""
    from app import repository

    wish = get_wish(conn, wish_id)
    if wish["status"] == "acquired":
        raise BadInput("Already marked as acquired")
    price = wish["seen_price"] if wish["seen_price"] is not None else wish["target_price"]
    notes = wish["notes"]
    if wish["kind"] == "gun":
        record = repository.create_firearm(
            conn,
            {
                "make": wish["make"],
                "model": wish["model"] or ("" if wish["make"] else wish["name"]),
                "caliber": wish["caliber"],
                "purchase_price": price,
                "purchase_date": today,
                "notes": notes,
                "tracker_name": wish["tracker_name"],
                "tracker_type": wish["tracker_type"],
            },
            today,
        )
        made_as, path = "firearm", f"#/firearms/{record['id']}/edit"
    elif wish["kind"] == "ammo":
        record = repository.create_ammo(
            conn,
            {"caliber": wish["caliber"], "brand": wish["make"] or ("" if wish["caliber"] else wish["name"]), "load": wish["model"], "notes": notes, "quantity": 0},
        )
        made_as, path = "ammo", f"#/more/ammo/{record['id']}/edit"
    else:
        record = repository.create_accessory(
            conn,
            {
                "kind": _accessory_kind(wish),
                "make": wish["make"],
                "model": wish["model"] or ("" if wish["make"] else wish["name"]),
                "purchase_price": price,
                "purchase_date": today,
                "notes": notes,
            },
            today,
        )
        made_as, path = "accessory", f"#/more/accessories/{record['id']}/edit"
    with transaction(conn):
        conn.execute(
            "UPDATE wishlist SET status = 'acquired', acquired_on = ?, acquired_as = ?, acquired_id = ?, updated_at = ? WHERE id = ?",
            (today, made_as, record["id"], utcnow_iso(), wish_id),
        )
    return {"wish": get_wish(conn, wish_id), "created": {"type": made_as, "id": record["id"], "path": path}}


def reopen(conn: sqlite3.Connection, wish_id: int) -> dict:
    row = _require(conn, wish_id)
    if row["status"] != "acquired":
        return get_wish(conn, wish_id)
    with transaction(conn):
        conn.execute(
            "UPDATE wishlist SET status = 'wanted', acquired_on = NULL, acquired_as = '', acquired_id = NULL, sort_order = ?, updated_at = ? WHERE id = ?",
            (_next_order(conn, row["priority"]), utcnow_iso(), wish_id),
        )
    return get_wish(conn, wish_id)
