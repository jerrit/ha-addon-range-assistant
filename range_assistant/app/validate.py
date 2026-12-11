"""Small parsers shared by the database layer."""

from __future__ import annotations

from datetime import datetime

from app.errors import BadInput


def clean_text(value, field: str, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise BadInput(f"{field} must be text")
    value = value.strip()
    if required and not value:
        raise BadInput(f"{field} is required")
    if len(value) > limit:
        raise BadInput(f"{field} is too long")
    return value


def parse_clock(value, field: str = "Time") -> str | None:
    """HH:MM or HH:MM:SS. Blank means no clock time was entered."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise BadInput(f"{field} must be a time")
    pieces = value.strip().split(":")
    if len(pieces) == 2:
        pieces.append("00")
    if len(pieces) != 3 or not all(part.isdigit() for part in pieces):
        raise BadInput(f"{field} must be HH:MM")
    hour, minute, second = (int(part) for part in pieces)
    if hour > 23 or minute > 59 or second > 59:
        raise BadInput(f"{field} must be HH:MM")
    return f"{hour:02d}:{minute:02d}:{second:02d}"


def parse_date(value, field: str, required: bool = False) -> str | None:
    if value is None or value == "":
        if required:
            raise BadInput(f"{field} is required")
        return None
    if not isinstance(value, str):
        raise BadInput(f"{field} must be a date")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise BadInput(f"{field} must be YYYY-MM-DD") from exc
    return value


def parse_int(value, field: str, minimum: int = 0, required: bool = True) -> int | None:
    if value is None or value == "":
        if required:
            raise BadInput(f"{field} is required")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise BadInput(f"{field} must be a whole number")
    if isinstance(value, float) and not value.is_integer():
        raise BadInput(f"{field} must be a whole number")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise BadInput(f"{field} must be a whole number") from exc
    if number < minimum:
        raise BadInput(f"{field} must be at least {minimum}")
    return number


def dollars_to_cents(value, field: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise BadInput(f"{field} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise BadInput(f"{field} must be a number") from exc
    if number < 0:
        raise BadInput(f"{field} cannot be negative")
    if number > 10_000_000:
        raise BadInput(f"{field} is too large")
    return int(round(number * 100))


def cents_to_dollars(cents: int | None) -> float | None:
    if cents is None:
        return None
    return round(cents / 100, 2)
