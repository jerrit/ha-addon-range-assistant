"""Runtime paths and add-on options.

Home Assistant writes /data/options.json. Environment variables override it
so the same process can run on a laptop.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

APP_VERSION = "1.12.0"


@dataclass
class Settings:
    data_dir: Path
    db_path: Path
    files_dir: Path
    thumbs_dir: Path
    backup_dir: Path
    mqtt_enabled: bool
    mqtt_host: str
    mqtt_port: int
    mqtt_username: str
    mqtt_password: str
    mqtt_discovery_prefix: str
    expiration_warning_days: int
    weather_entity: str = ""
    reset_pin: bool = False
    recall_watch: bool = True
    recall_notify: str = ""
    price_notify: str = ""
    version: str = APP_VERSION

    def ensure_dirs(self) -> None:
        for folder in (
            self.data_dir,
            self.files_dir,
            self.thumbs_dir,
            self.backup_dir,
            self.data_dir / "tmp",
        ):
            folder.mkdir(parents=True, exist_ok=True)


def as_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return None
    return value


def load_settings() -> Settings:
    data_dir = Path(_env("DATA_DIR") or "/data")
    options_path = Path(_env("OPTIONS_PATH") or (data_dir / "options.json"))
    options: dict = {}
    if options_path.is_file():
        try:
            loaded = json.loads(options_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                options = loaded
        except json.JSONDecodeError:
            log.warning("Ignoring unreadable options file at %s", options_path)

    def pick(env_name: str, option_name: str, default):
        from_env = _env(env_name)
        if from_env is not None:
            return from_env
        if option_name in options and options[option_name] is not None:
            return options[option_name]
        return default

    try:
        port = int(pick("MQTT_PORT", "mqtt_port", 1883))
    except (TypeError, ValueError):
        port = 1883
    if port < 1 or port > 65535:
        port = 1883

    try:
        warning = int(pick("EXPIRATION_WARNING_DAYS", "expiration_warning_days", 90))
    except (TypeError, ValueError):
        warning = 90
    warning = min(3650, max(1, warning))

    prefix = str(pick("MQTT_DISCOVERY_PREFIX", "mqtt_discovery_prefix", "homeassistant"))
    prefix = prefix.strip().strip("/") or "homeassistant"

    return Settings(
        data_dir=data_dir,
        db_path=data_dir / "range_assistant.db",
        files_dir=data_dir / "files",
        thumbs_dir=data_dir / "thumbs",
        backup_dir=data_dir / "backups",
        mqtt_enabled=as_bool(pick("MQTT_ENABLED", "mqtt_enabled", False)),
        mqtt_host=str(pick("MQTT_HOST", "mqtt_host", "") or "").strip(),
        mqtt_port=port,
        mqtt_username=str(pick("MQTT_USERNAME", "mqtt_username", "") or ""),
        mqtt_password=str(pick("MQTT_PASSWORD", "mqtt_password", "") or ""),
        mqtt_discovery_prefix=prefix,
        expiration_warning_days=warning,
        weather_entity=str(pick("WEATHER_ENTITY", "weather_entity", "") or "").strip(),
        reset_pin=as_bool(pick("RESET_PIN", "reset_pin", False)),
        recall_watch=as_bool(pick("RECALL_WATCH", "recall_watch", True), True),
        recall_notify=str(pick("RECALL_NOTIFY", "recall_notify", "") or "").strip(),
        # Price alerts use their own service, or the recall one when it is left empty.
        price_notify=str(pick("PRICE_NOTIFY", "price_notify", "") or "").strip(),
    )
