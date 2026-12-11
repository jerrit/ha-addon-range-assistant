"""Current weather from a Home Assistant weather entity, via the Supervisor.

Set the add-on option `weather_entity` (for example `weather.forecast_home`).
The add-on reads it through the Supervisor's Home Assistant API proxy with the
SUPERVISOR_TOKEN it is given. Anything that goes wrong (option not set, no
token, entity missing or unavailable, slow network) returns None, and the
range day is saved without weather, as before.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

CONDITIONS = {
    "clear-night": "Clear", "cloudy": "Cloudy", "exceptional": "Severe weather", "fog": "Fog", "hail": "Hail",
    "lightning": "Lightning", "lightning-rainy": "Thunderstorms", "partlycloudy": "Partly cloudy", "pouring": "Heavy rain",
    "rainy": "Rain", "snowy": "Snow", "snowy-rainy": "Sleet", "sunny": "Sunny", "windy": "Windy", "windy-variant": "Windy",
}
ENTITY_RE = re.compile(r"^weather\.[a-z0-9_]+$")


def _base_url() -> str:
    return os.environ.get("SUPERVISOR_URL", "http://supervisor").rstrip("/")


def _number(value) -> str | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return str(int(round(number)))


def describe(state: dict) -> str | None:
    condition = state.get("state")
    if not condition or condition in ("unavailable", "unknown"):
        return None
    attrs = state.get("attributes") or {}
    parts = []
    temp = _number(attrs.get("temperature"))
    if temp is not None:
        unit = attrs.get("temperature_unit") or "°"
        parts.append(f"{temp}{unit}")
    parts.append(CONDITIONS.get(condition, condition.replace("-", " ").capitalize()))
    wind = _number(attrs.get("wind_speed"))
    if wind is not None and wind != "0":
        unit = attrs.get("wind_speed_unit") or ""
        parts.append(f"wind {wind} {unit}".strip())
    humidity = _number(attrs.get("humidity"))
    if humidity is not None:
        parts.append(f"{humidity}% humidity")
    return ", ".join(parts)[:120]


def current_weather(entity: str, timeout: float = 3.0) -> tuple[str | None, str]:
    """Return (text, status). Status is 'ok', 'off', or a short reason."""
    entity = (entity or "").strip()
    if not entity:
        return None, "off"
    if not ENTITY_RE.match(entity):
        return None, "weather_entity must look like weather.home"
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None, "Home Assistant API not available"
    req = urllib.request.Request(
        f"{_base_url()}/core/api/states/{entity}",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            state = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        reason = "entity not found" if exc.code == 404 else f"Home Assistant answered {exc.code}"
        log.info("Weather lookup for %s failed: %s", entity, reason)
        return None, reason
    except Exception as exc:  # network, timeout, bad JSON
        log.info("Weather lookup for %s failed: %s", entity, exc.__class__.__name__)
        return None, "Home Assistant not reachable"
    text = describe(state if isinstance(state, dict) else {})
    return (text, "ok") if text else (None, "weather entity unavailable")
