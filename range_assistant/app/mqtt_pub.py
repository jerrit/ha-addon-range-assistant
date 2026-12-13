"""MQTT discovery for Home Assistant.

Serial numbers, license numbers, holder names, notes, purchase details,
ammo cost and storage, and per-gun storage locations are never put on a topic. Location names
appear only on the optional per-location gun-count sensor.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from datetime import datetime

import paho.mqtt.client as mqtt

from app.db import connect
from app.lock import data_lock
from app.repository import (
    dashboard,
    list_ammo,
    list_firearms,
    list_licenses,
    list_locations,
)
from app.settings import APP_VERSION, Settings

log = logging.getLogger(__name__)

STATUS_TOPIC = "range_assistant/status"


def _one_line(value, limit: int = 80) -> str:
    return " ".join(str(value or "").split())[:limit]


def _timestamp_state(value: str) -> str:
    text = value if "T" in value else f"{value}T00:00:00"
    if text.endswith("Z") or "+" in text[10:] or (len(text) > 19 and text[19] == "-"):
        return text
    offset = datetime.now().astimezone().strftime("%z") or "+0000"
    if len(offset) == 5:
        offset = offset[:3] + ":" + offset[3:]
    return text + offset


def collect_snapshot(conn, today, warning_days: int) -> dict:
    """Fields that are safe to publish. Secrets are not copied onto this dict."""
    from app import features
    from app.sessions import active_session_id, get_session, malfunction_totals

    # A feature that is switched off publishes nothing: its sensors are removed from
    # Home Assistant (retained discovery is cleared) and come back when it is turned on.
    on = features.states(conn)
    malfunctions = malfunction_totals(conn)
    live_id = active_session_id(conn)
    live = get_session(conn, live_id) if live_id else None
    firearms = []
    owned = list_firearms(conn, status="owned")
    bag = [g for g in owned if g.get("location_kind") == "bag"]
    due = [g for g in owned if g["cleaning_due"] or g.get("parts_due")]
    def label(g):
        return _one_line(f"{g['make']} {g['model']}".strip(), 60) or f"Firearm {g['id']}"
    if live is not None:
        message = f"Range session running · {live['total_rounds']} rounds"
    else:
        # Count only: which gun is stored where is never published.
        message = f"Range Mode is ready · {len(bag)} gun{'s' if len(bag) != 1 else ''} in your range bag" if bag else "Range Mode is ready. Pick your guns when you get there."
        if due:
            message += " · Needs maintenance: " + ", ".join(label(g) for g in due[:3])
    nudge = {
        "message": _one_line(message, 250),
        "session_active": live is not None,
        "bag_gun_count": len(bag),
        "maintenance_due": [label(g) for g in due],
        "open_path": "#/session/start",
    } if on["range_nudge"] else None
    for gun in owned:
        firearms.append(
            {
                "id": gun["id"],
                "make": gun["make"],
                "model": gun["model"],
                "caliber": gun["caliber"],
                "lifetime_rounds": gun["lifetime_rounds"],
                "rounds_since_cleaning": gun["rounds_since_cleaning"],
                "last_fired": gun["last_fired"],
                "cleaning_due": gun["cleaning_due"] if on["maintenance"] else None,
                "cleaning_interval": gun["cleaning_interval"],
                "malfunctions": malfunctions.get(gun["id"], 0) if on["malfunctions"] else None,
            }
        )
    licenses = []
    for item in list_licenses(conn, today, warning_days):
        if not item["expiration_date"]:
            continue
        licenses.append(
            {
                "id": item["id"],
                "doc_type": item["doc_type"],
                "issuing_state": item["issuing_state"],
                "days_until_expiration": item["days_until_expiration"],
                "expiring_soon": item["expiring_soon"],
            }
        )
    home = dashboard(conn, today, warning_days)
    ammo = [
        {
            "id": line["id"],
            "caliber": line["caliber"],
            "brand": line["brand"],
            "load": line["load"],
            "on_hand": line["on_hand"],
            "low_stock": line["low_stock"],
        }
        for line in (list_ammo(conn) if on["ammo"] else [])
    ]
    return {
        "nudge": nudge,
        "ammo": ammo,
        "firearms": firearms,
        "licenses": licenses,
        "locations": [
            {"id": loc["id"], "name": loc["name"], "gun_count": loc["gun_count"]}
            for loc in list_locations(conn)
        ],
        "collection": {
            "gun_count": home["firearm_count"],
            "total_value": home["total_value"],
            "total_rounds": home["total_rounds"],
            "days_since_range": home["days_since_range"],
            "range_days_this_year": home["range_days_this_year"],
            "needs_attention": len(home["needs_attention"]),
            "batteries_due": home["batteries_due"] if on["batteries"] else None,
            "recalls_new": home["recalls_new"] if on["recall_watch"] else None,
            "price_alerts": home["price_alerts"] if on["price_watch"] and on["wishlist"] else None,
            "ammo_on_hand": home["ammo_on_hand"] if on["ammo"] else None,
            "session_active": live is not None,
            "session_rounds": live["total_rounds"] if live else 0,
        },
    }


def _device_collection() -> dict:
    return {
        "identifiers": ["ra_collection"],
        "name": "Range Assistant",
        "manufacturer": "Range Assistant",
        "model": "Collection",
        "sw_version": APP_VERSION,
    }


def _device_firearm(gun: dict) -> dict:
    name = _one_line(f"{gun['make']} {gun['model']}".strip())
    if gun.get("caliber"):
        name = _one_line(f"{name} · {gun['caliber']}".strip(" ·"))
    if not name:
        name = f"Firearm {gun['id']}"
    return {
        "identifiers": [f"ra_firearm_{gun['id']}"],
        "name": name,
        "manufacturer": _one_line(gun["make"]) or "Range Assistant",
        "model": _one_line(gun["model"]) or "Firearm",
        "sw_version": APP_VERSION,
        "via_device": "ra_collection",
    }


def _config(component: str, object_id: str, prefix: str) -> str:
    return f"{prefix}/{component}/range_assistant/{object_id}/config"


def _sensor(device: dict, object_id: str, name: str, state_topic: str, **extra) -> dict:
    payload = {
        "name": name,
        "unique_id": object_id,
        "object_id": object_id,
        "state_topic": state_topic,
        "availability_topic": STATUS_TOPIC,
        "payload_available": "online",
        "payload_not_available": "offline",
        "device": device,
        "origin": {"name": "Range Assistant", "sw": APP_VERSION},
    }
    payload.update(extra)
    return payload


def build_messages(snapshot: dict, prefix: str = "homeassistant") -> list[tuple[str, str]]:
    """Discovery configs and states. Every string here is safe to retain on the broker."""
    messages: list[tuple[str, str]] = []
    collection = _device_collection()
    stats = snapshot["collection"]

    def add_sensor(device, object_id, name, state_topic, state: str, **extra):
        messages.append(
            (
                _config("sensor", object_id, prefix),
                json.dumps(_sensor(device, object_id, name, state_topic, **extra), ensure_ascii=False),
            )
        )
        messages.append((state_topic, state))

    def add_binary(device, object_id, name, state_topic, state: str, **extra):
        payload = _sensor(device, object_id, name, state_topic, **extra)
        payload["payload_on"] = "on"
        payload["payload_off"] = "off"
        messages.append((_config("binary_sensor", object_id, prefix), json.dumps(payload, ensure_ascii=False)))
        messages.append((state_topic, state))

    add_sensor(
        collection,
        "ra_gun_count",
        "Gun count",
        "range_assistant/collection/gun_count",
        str(stats["gun_count"]),
        state_class="measurement",
        icon="mdi:pistol",
    )
    add_sensor(
        collection,
        "ra_total_value",
        "Total value",
        "range_assistant/collection/total_value",
        f"{float(stats['total_value']):.2f}",
        device_class="monetary",
        unit_of_measurement="USD",
        state_class="measurement",
        icon="mdi:cash",
    )
    add_sensor(
        collection,
        "ra_total_rounds",
        "Total rounds",
        "range_assistant/collection/total_rounds",
        str(stats["total_rounds"]),
        state_class="total_increasing",
        unit_of_measurement="rounds",
        icon="mdi:counter",
    )
    days = stats["days_since_range"]
    add_sensor(
        collection,
        "ra_days_since_range",
        "Days since last range day",
        "range_assistant/collection/days_since_range",
        "unknown" if days is None else str(days),
        state_class="measurement",
        unit_of_measurement="d",
        icon="mdi:calendar-clock",
    )
    add_sensor(
        collection,
        "ra_range_days_this_year",
        "Range days this year",
        "range_assistant/collection/range_days_this_year",
        str(stats["range_days_this_year"]),
        state_class="measurement",
        icon="mdi:target",
    )
    add_sensor(
        collection,
        "ra_needs_attention",
        "Needs attention",
        "range_assistant/collection/needs_attention",
        str(stats.get("needs_attention", 0)),
        state_class="measurement",
        icon="mdi:alert-circle-outline",
    )
    if stats.get("batteries_due") is not None:
        add_sensor(
            collection,
            "ra_batteries_due",
            "Batteries due",
            "range_assistant/collection/batteries_due",
            str(stats.get("batteries_due", 0)),
            state_class="measurement",
            icon="mdi:battery-alert-variant-outline",
        )
    if stats.get("recalls_new") is not None:
        add_sensor(
            collection,
            "ra_possible_recalls",
            "Possible recalls",
            "range_assistant/collection/possible_recalls",
            str(stats.get("recalls_new", 0)),
            state_class="measurement",
            icon="mdi:alert-octagon-outline",
        )
    if stats.get("price_alerts") is not None:
        add_sensor(
            collection,
            "ra_price_alerts",
            "Price watch alerts",
            "range_assistant/collection/price_alerts",
            str(stats.get("price_alerts", 0)),
            state_class="measurement",
            icon="mdi:tag-arrow-down-outline",
        )
    if stats.get("ammo_on_hand") is not None:
        add_sensor(
            collection,
            "ra_ammo_on_hand",
            "Ammo on hand",
            "range_assistant/collection/ammo_on_hand",
            str(stats.get("ammo_on_hand", 0)),
            state_class="measurement",
            unit_of_measurement="rounds",
            icon="mdi:ammunition",
        )
    add_binary(
        collection,
        "ra_range_session_active",
        "Range session active",
        "range_assistant/collection/session_active",
        "on" if stats.get("session_active") else "off",
        device_class="running",
        icon="mdi:target-account",
    )
    add_sensor(
        collection,
        "ra_session_rounds",
        "Range session rounds",
        "range_assistant/collection/session_rounds",
        str(stats.get("session_rounds", 0)),
        state_class="measurement",
        unit_of_measurement="rounds",
        icon="mdi:counter",
    )
    nudge = snapshot.get("nudge")
    if nudge:
        add_sensor(
            collection,
            "ra_range_nudge",
            "Range nudge",
            "range_assistant/collection/range_nudge",
            nudge["message"],
            json_attributes_topic="range_assistant/collection/range_nudge/attributes",
            icon="mdi:target",
        )
        messages.append((
            "range_assistant/collection/range_nudge/attributes",
            json.dumps({k: v for k, v in nudge.items() if k != "message"}, ensure_ascii=False),
        ))
    for line in snapshot.get("ammo", []):
        label = _one_line(" ".join(part for part in (line["caliber"], line["brand"], line["load"]) if part)) or "Ammo"
        device = {
            "identifiers": [f"ra_ammo_{line['id']}"],
            "name": f"Ammo {label}",
            "manufacturer": _one_line(line["brand"]) or "Range Assistant",
            "model": "Ammo",
            "via_device": "ra_collection",
        }
        base = f"range_assistant/ammo/{line['id']}"
        add_sensor(
            device,
            f"ra_ammo_{line['id']}_quantity",
            "Quantity",
            f"{base}/quantity",
            str(line["on_hand"]),
            state_class="measurement",
            unit_of_measurement="rounds",
            icon="mdi:ammunition",
        )
        add_binary(
            device,
            f"ra_ammo_{line['id']}_low_stock",
            "Low stock",
            f"{base}/low_stock",
            "on" if line["low_stock"] else "off",
            device_class="problem",
            icon="mdi:ammunition",
        )
    for loc in snapshot["locations"]:
        add_sensor(
            collection,
            f"ra_location_{loc['id']}_gun_count",
            _one_line(f"{loc['name']} guns", 80),
            f"range_assistant/location/{loc['id']}/gun_count",
            str(loc["gun_count"]),
            state_class="measurement",
            icon="mdi:safe",
        )
    for gun in snapshot["firearms"]:
        device = _device_firearm(gun)
        base = f"range_assistant/firearm/{gun['id']}"
        add_sensor(
            device,
            f"ra_firearm_{gun['id']}_lifetime_rounds",
            "Lifetime rounds",
            f"{base}/lifetime_rounds",
            str(gun["lifetime_rounds"]),
            state_class="total_increasing",
            unit_of_measurement="rounds",
            icon="mdi:counter",
        )
        add_sensor(
            device,
            f"ra_firearm_{gun['id']}_rounds_since_cleaning",
            "Rounds since cleaning",
            f"{base}/rounds_since_cleaning",
            str(gun["rounds_since_cleaning"]),
            state_class="measurement",
            unit_of_measurement="rounds",
            icon="mdi:broom",
        )
        if gun.get("last_fired"):
            add_sensor(
                device,
                f"ra_firearm_{gun['id']}_last_fired",
                "Last fired",
                f"{base}/last_fired",
                _timestamp_state(gun["last_fired"]),
                device_class="timestamp",
                icon="mdi:calendar",
            )
        if gun.get("cleaning_due") is not None:
            add_binary(
                device,
                f"ra_firearm_{gun['id']}_cleaning_due",
                "Cleaning due",
                f"{base}/cleaning_due",
                "on" if gun["cleaning_due"] else "off",
                device_class="problem",
                icon="mdi:broom",
            )
        if gun.get("malfunctions") is not None:
            add_sensor(
                device,
                f"ra_firearm_{gun['id']}_malfunctions",
                "Malfunctions",
                f"{base}/malfunctions",
                str(gun.get("malfunctions", 0)),
                state_class="total",
                icon="mdi:wrench-clock",
            )
    for item in snapshot["licenses"]:
        label = _one_line(f"{item['doc_type']} {item['issuing_state']}".strip()) or "License"
        device = {
            "identifiers": [f"ra_license_{item['id']}"],
            "name": label,
            "manufacturer": "Range Assistant",
            "model": "License",
            "via_device": "ra_collection",
        }
        base = f"range_assistant/license/{item['id']}"
        add_sensor(
            device,
            f"ra_license_{item['id']}_days_until_expiration",
            f"{label} days until expiration",
            f"{base}/days_until_expiration",
            str(item["days_until_expiration"]),
            state_class="measurement",
            unit_of_measurement="d",
            icon="mdi:calendar-clock",
        )
        add_binary(
            device,
            f"ra_license_{item['id']}_expiring_soon",
            f"{label} expiring soon",
            f"{base}/expiring_soon",
            "on" if item["expiring_soon"] else "off",
            device_class="problem",
            icon="mdi:calendar-alert",
        )
    return messages


def supervisor_mqtt() -> dict | None:
    """Read the Mosquitto add-on from the Supervisor services API, when it is installed."""
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    if not token:
        return None
    request = urllib.request.Request(
        "http://supervisor/services/mqtt",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            body = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        log.warning("Supervisor MQTT service is not available (%s)", exc.__class__.__name__)
        return None
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict) or not data.get("host"):
        return None
    return data


RETRY_SECONDS = 60


class MqttPublisher:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.connected = False
        self._client = None
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()
        self._known: set[str] = set()
        self._topics_path = settings.data_dir / "mqtt_topics.json"
        self._broker = None
        self._stopping = threading.Event()
        self._retry: threading.Thread | None = None

    def start(self) -> None:
        if self._try_start():
            return
        log.warning(
            "MQTT is enabled but no broker is configured and the Supervisor MQTT service was not found. "
            "Retrying every %s seconds.",
            RETRY_SECONDS,
        )
        # Mosquitto may be installed or started after this add-on, so keep looking.
        self._retry = threading.Thread(target=self._retry_loop, name="mqtt-resolve", daemon=True)
        self._retry.start()

    def _retry_loop(self) -> None:
        while not self._stopping.wait(RETRY_SECONDS):
            try:
                if self._try_start():
                    if self._stopping.is_set():  # stop() ran while this was connecting
                        self.stop()
                    return
            except Exception:
                log.exception("MQTT start failed; retrying")

    def _try_start(self) -> bool:
        broker = self._resolve()
        if broker is None:
            return False
        host, port, username, password, use_tls = broker
        self._broker = (host, port)
        self._known = self._load_known()
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="range_assistant",
            protocol=mqtt.MQTTv311,
        )
        if username:
            client.username_pw_set(username, password or None)
        if use_tls:
            client.tls_set()
        client.will_set(STATUS_TOPIC, "offline", qos=1, retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.connect_async(host, port, keepalive=30)
        client.loop_start()
        self._client = client
        log.info("MQTT connecting to %s:%s", host, port)
        return True

    def stop(self) -> None:
        self._stopping.set()
        client = self._client
        if client is None:
            return
        try:
            client.publish(STATUS_TOPIC, "offline", qos=1, retain=True)
            client.loop_stop()
            client.disconnect()
        except Exception:
            log.warning("MQTT disconnect failed")

    def notify(self) -> None:
        if self._client is None:
            return
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(0.4, self.publish_all)
            self._timer.daemon = True
            self._timer.start()

    def _resolve(self):
        if self.settings.mqtt_host:
            return (
                self.settings.mqtt_host,
                self.settings.mqtt_port,
                self.settings.mqtt_username,
                self.settings.mqtt_password,
                False,
            )
        found = supervisor_mqtt()
        if not found:
            return None
        return (
            str(found["host"]),
            int(found.get("port") or 1883),
            str(found.get("username") or ""),
            str(found.get("password") or ""),
            bool(found.get("ssl")),
        )

    def _load_known(self) -> set[str]:
        if not self._topics_path.is_file():
            return set()
        try:
            loaded = json.loads(self._topics_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return set()
        if isinstance(loaded, list):
            return {item for item in loaded if isinstance(item, str)}
        return set()

    def _save_known(self) -> None:
        try:
            self._topics_path.write_text(json.dumps(sorted(self._known)), encoding="utf-8")
        except OSError:
            log.warning("Could not record MQTT topics")

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        # paho 2.x passes a ReasonCode (2.2 dropped int() on it); older code paths pass an int.
        failed = getattr(reason_code, "is_failure", None)
        if failed is None:
            failed = int(reason_code) != 0
        if failed:
            log.warning("MQTT connection refused (%s)", reason_code)
            self.connected = False
            return
        self.connected = True
        client.publish(STATUS_TOPIC, "online", qos=1, retain=True)
        self.publish_all()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.connected = False

    def _snapshot(self) -> dict:
        from app.repository import parse_today

        with data_lock:
            conn = connect(self.settings.db_path)
            try:
                return collect_snapshot(conn, parse_today(), self.settings.expiration_warning_days)
            finally:
                conn.close()

    def publish_all(self) -> None:
        with self._lock:
            client = self._client
            if client is None or not self.connected:
                return
            try:
                snapshot = self._snapshot()
                messages = build_messages(snapshot, self.settings.mqtt_discovery_prefix)
            except Exception:
                log.exception("MQTT snapshot failed")
                return
            current: set[str] = set()
            for topic, payload in messages:
                client.publish(topic, payload, qos=1, retain=True)
                current.add(topic)
            for stale in self._known - current:
                if stale != STATUS_TOPIC:
                    client.publish(stale, "", qos=1, retain=True)
            self._known = current
            self._save_known()


def snapshot_for_settings(settings: Settings) -> dict:
    from app.repository import parse_today

    with data_lock:
        conn = connect(settings.db_path)
        try:
            return collect_snapshot(conn, parse_today(), settings.expiration_warning_days)
        finally:
            conn.close()
