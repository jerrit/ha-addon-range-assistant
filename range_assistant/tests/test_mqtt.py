from datetime import date, timedelta

from app.db import connect, migrate
from app.mqtt_pub import build_messages, collect_snapshot
from app.repository import (
    create_firearm,
    create_license,
    create_location,
    create_range_day,
)


def test_mqtt_payloads_omit_secrets(tmp_path):
    connection = connect(tmp_path / "t.db")
    migrate(connection, tmp_path / "backups")
    place = create_location(connection, {"name": "LOC-CANARY-SAFE"})
    gun = create_firearm(
        connection,
        {
            "make": "Glock",
            "model": "19",
            "caliber": "9mm",
            "serial": "SN-CANARY-99881",
            "notes": "NOTES-CANARY-SECRET",
            "purchased_from": "SHOP-CANARY",
            "location_id": place["id"],
            "cleaning_interval": 100,
        },
        "2024-01-01",
    )
    from app.repository import add_serial

    add_serial(connection, gun["id"], {"label": "Slide", "serial": "SLIDE-CANARY-77661"})
    create_range_day(
        connection,
        {"shot_date": "2024-04-01", "guns": [{"firearm_id": gun["id"], "rounds": 150}]},
    )
    today = date(2026, 6, 1)
    create_license(
        connection,
        {
            "doc_type": "CCW",
            "issuing_state": "TX",
            "license_number": "LIC-CANARY-55443",
            "holder_name": "HOLDER-CANARY",
            "notes": "NOTES-CANARY-SECRET",
            "expiration_date": (today + timedelta(days=30)).isoformat(),
            "firearm_id": gun["id"],
        },
        today,
        90,
    )
    snapshot = collect_snapshot(connection, today, 90)
    assert "serial" not in snapshot["firearms"][0]
    assert "LIC-CANARY-55443" not in str(snapshot["licenses"])
    assert snapshot["firearms"][0]["cleaning_due"] is True
    assert snapshot["firearms"][0]["lifetime_rounds"] == 150

    messages = build_messages(snapshot, "homeassistant")
    blob = "\n".join(f"{topic} {payload}" for topic, payload in messages)
    for secret in (
        "SN-CANARY-99881",
        "SLIDE-CANARY-77661",
        "LIC-CANARY-55443",
        "HOLDER-CANARY",
        "NOTES-CANARY-SECRET",
        "SHOP-CANARY",
    ):
        assert secret not in blob
    firearm_blob = "\n".join(
        f"{topic} {payload}" for topic, payload in messages if "firearm" in topic or "ra_firearm_" in topic
    )
    assert "LOC-CANARY-SAFE" not in firearm_blob
    assert "LOC-CANARY-SAFE" in blob
    assert "Glock" in firearm_blob
    states = {topic: payload for topic, payload in messages}
    assert states["range_assistant/firearm/1/lifetime_rounds"] == "150"
    assert states["range_assistant/firearm/1/cleaning_due"] == "on"
    assert states["range_assistant/license/1/expiring_soon"] == "on"
    assert "ra_license_1_days_until_expiration" in blob
    assert "CCW TX" in blob
    connection.close()


def test_broker_lookup_retries_until_mosquitto_appears(tmp_path, monkeypatch):
    import threading

    from app import mqtt_pub
    from app.settings import load_settings

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MQTT_HOST", raising=False)
    monkeypatch.setattr(mqtt_pub, "RETRY_SECONDS", 0.01)
    answers = [None, None, {"host": "core-mosquitto", "port": 1883}]
    monkeypatch.setattr(mqtt_pub, "supervisor_mqtt", lambda: answers.pop(0) if answers else None)
    started = threading.Event()
    publisher = mqtt_pub.MqttPublisher(load_settings())
    monkeypatch.setattr(publisher, "_try_start", lambda: (publisher._resolve() is not None) and (started.set() or True))
    publisher.start()
    assert started.wait(2)
    publisher.stop()


def test_config_asks_supervisor_for_mqtt():
    from pathlib import Path

    config = (Path(__file__).resolve().parents[1] / "config.yaml").read_text()
    assert "mqtt:want" in config


def test_on_connect_accepts_paho_reason_codes(tmp_path, monkeypatch):
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.reasoncodes import ReasonCode

    from app import mqtt_pub
    from app.settings import load_settings

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    publisher = mqtt_pub.MqttPublisher(load_settings())
    published = []
    monkeypatch.setattr(publisher, "publish_all", lambda: published.append("all"))

    class Client:
        def publish(self, *args, **kwargs):
            published.append(args[0])

    publisher._on_connect(Client(), None, None, ReasonCode(PacketTypes.CONNACK, identifier=0), None)
    assert publisher.connected and "all" in published
    publisher._on_connect(Client(), None, None, ReasonCode(PacketTypes.CONNACK, "Not authorized"), None)
    assert not publisher.connected
    publisher._on_connect(Client(), None, None, 0, None)
    assert publisher.connected
