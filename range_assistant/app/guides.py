"""Per-firearm cleaning guide links.

A guide is a title plus an http(s) URL the owner saved (a manual PDF, a
field-strip video). The "Find a guide" buttons build search URLs on the client;
this module stores the links and offers built-in suggestions for a few common
models. Nothing here is seeded into a database.
"""

from __future__ import annotations

import re
import sqlite3
from urllib.parse import urlsplit

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.guide_suggestions import SUGGESTIONS
from app.validate import clean_text

MAX_URL = 1000


def clean_url(value, field: str = "Link") -> str:
    """Return a trimmed http(s) URL, or raise. Rejects javascript:, data:, file: and bare words."""
    url = clean_text(value, field, MAX_URL, required=True)
    if re.search(r"[\s<>\"']", url):
        raise BadInput(f"{field} must be a single web address")
    if "://" not in url and not url.startswith("//"):
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or "." not in parts.netloc.split("@")[-1]:
        raise BadInput(f"{field} must start with http:// or https://")
    return url


def _guide(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "firearm_id": row["firearm_id"],
        "title": row["title"],
        "url": row["url"],
        "sort_order": row["sort_order"],
    }


def _require_gun(conn: sqlite3.Connection, firearm_id: int) -> None:
    if conn.execute("SELECT 1 FROM firearms WHERE id = ?", (firearm_id,)).fetchone() is None:
        raise NotFound("Firearm not found")


def list_guides(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM firearm_guides WHERE firearm_id = ? ORDER BY sort_order, id", (firearm_id,)
    ).fetchall()
    return [_guide(row) for row in rows]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def suggest(make: str, model: str, existing_urls: set[str] | None = None) -> list[dict]:
    """Built-in guide links for a make/model, minus ones already saved."""
    text = f"{_norm(make)} {_norm(model)}".strip()
    found: list[dict] = []
    if not text:
        return found
    for entry in SUGGESTIONS:
        if re.search(entry["pattern"], text):
            for link in entry["links"]:
                if link["url"] not in (existing_urls or set()) and link not in found:
                    found.append(dict(link))
    return found


def firearm_guides(conn: sqlite3.Connection, firearm_id: int, make: str, model: str) -> dict:
    guides = list_guides(conn, firearm_id)
    return {"guides": guides, "suggestions": suggest(make, model, {item["url"] for item in guides})}


def add_guide(conn: sqlite3.Connection, firearm_id: int, data: dict) -> dict:
    _require_gun(conn, firearm_id)
    url = clean_url(data.get("url"))
    title = clean_text(data.get("title"), "Title", 120) or urlsplit(url).netloc.removeprefix("www.")
    order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM firearm_guides WHERE firearm_id = ?", (firearm_id,)
    ).fetchone()[0]
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO firearm_guides (firearm_id, title, url, sort_order, created_at) VALUES (?, ?, ?, ?, ?)",
            (firearm_id, title, url, order, utcnow_iso()),
        )
    return _guide(conn.execute("SELECT * FROM firearm_guides WHERE id = ?", (cursor.lastrowid,)).fetchone())


def update_guide(conn: sqlite3.Connection, guide_id: int, data: dict) -> dict:
    row = conn.execute("SELECT * FROM firearm_guides WHERE id = ?", (guide_id,)).fetchone()
    if row is None:
        raise NotFound("Guide not found")
    url = clean_url(data["url"]) if "url" in data else row["url"]
    title = clean_text(data["title"], "Title", 120) if "title" in data else row["title"]
    if not title:
        title = urlsplit(url).netloc.removeprefix("www.")
    with transaction(conn):
        conn.execute("UPDATE firearm_guides SET title = ?, url = ? WHERE id = ?", (title, url, guide_id))
    return _guide(conn.execute("SELECT * FROM firearm_guides WHERE id = ?", (guide_id,)).fetchone())


def delete_guide(conn: sqlite3.Connection, guide_id: int) -> None:
    if conn.execute("SELECT 1 FROM firearm_guides WHERE id = ?", (guide_id,)).fetchone() is None:
        raise NotFound("Guide not found")
    with transaction(conn):
        conn.execute("DELETE FROM firearm_guides WHERE id = ?", (guide_id,))
