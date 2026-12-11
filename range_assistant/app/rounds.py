"""When rounds count toward the next cleaning.

A range day counts when it happened strictly after the latest cleaning.
Entered times are real clock times. Records that only have a date (older
rows, or a time left blank) stay on that calendar day and, on a shared day,
are ordered by when they were logged.
"""

from __future__ import annotations

from datetime import datetime


def local_now_naive() -> str:
    """Wall-clock timestamp in the container timezone, with no offset suffix."""
    return datetime.now().astimezone().replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")


def happened_after(later: dict, earlier: dict) -> bool:
    """True when `later` is strictly after `earlier`.

    Each event has date (YYYY-MM-DD), at (YYYY-MM-DDTHH:MM:SS), explicit
    (whether that clock time was entered), and created_at.
    """
    if later["date"] != earlier["date"]:
        return later["date"] > earlier["date"]
    if later["explicit"] and earlier["explicit"]:
        return later["at"] > earlier["at"]
    if not later["explicit"] and not earlier["explicit"]:
        return later["created_at"] > earlier["created_at"]
    return later["at"] > earlier["at"]


def latest_event(events: list[dict]) -> dict | None:
    best = None
    for event in events:
        if best is None or happened_after(event, best):
            best = event
    return best


def display_clock(at: str, explicit: bool) -> str:
    if not explicit or not at or "T" not in at:
        return ""
    return at[11:16]
