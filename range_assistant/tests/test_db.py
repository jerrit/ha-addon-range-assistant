import sqlite3
from datetime import date, timedelta

import pytest

from app.db import Migration, connect, current_version, migrate
from app.errors import BadInput, Conflict
from app.repository import (
    add_cleaning,
    create_firearm,
    create_license,
    create_location,
    create_range_day,
    delete_location,
    get_firearm,
    license_timing,
    list_range_days,
    update_firearm,
)
from app.suggestions import suggestions
from app.validate import cents_to_dollars, dollars_to_cents


@pytest.fixture
def conn(tmp_path):
    database = tmp_path / "t.db"
    connection = connect(database)
    migrate(connection, tmp_path / "backups")
    yield connection
    connection.close()


def test_money_round_trip():
    assert dollars_to_cents("19.99", "Price") == 1999
    assert dollars_to_cents(10.1, "Price") == 1010
    assert cents_to_dollars(1999) == 19.99
    assert dollars_to_cents("", "Price") is None
    with pytest.raises(BadInput):
        dollars_to_cents(-1, "Price")


def test_migration_is_idempotent_and_backs_up_before_the_next_one(tmp_path):
    database = tmp_path / "t.db"
    backups = tmp_path / "backups"
    connection = connect(database)
    assert migrate(connection, backups) == 1
    assert migrate(connection, backups) == 1
    assert current_version(connection) == 1
    assert not backups.exists() or not list(backups.glob("pre-migrate-*.db"))

    connection.execute(
        "INSERT INTO locations (name, sort_order, created_at) VALUES ('Safe', 0, 'now')"
    )
    extra = Migration(2, lambda db: db.execute("ALTER TABLE locations ADD COLUMN note TEXT"))
    assert migrate(connection, backups, migrations=[*_all_migrations(), extra]) == 2

    copies = list(backups.glob("pre-migrate-v1-*.db"))
    assert len(copies) == 1
    saved = sqlite3.connect(copies[0])
    columns = [row[1] for row in saved.execute("PRAGMA table_info(locations)")]
    assert "note" not in columns
    assert saved.execute("SELECT name FROM locations").fetchone()[0] == "Safe"
    saved.close()
    live_columns = [row[1] for row in connection.execute("PRAGMA table_info(locations)")]
    assert "note" in live_columns
    connection.close()


def _all_migrations():
    from app.db import MIGRATIONS

    return list(MIGRATIONS)


def _gun(conn, **extra):
    payload = {"make": "Glock", "model": "19", "serial": "ABC123", "caliber": "9mm"}
    payload.update(extra)
    return create_firearm(conn, payload, "2024-01-01")


def test_rounds_since_cleaning_skip_the_cleaning_date(conn):
    gun = _gun(conn, cleaning_interval=100)
    create_range_day(conn, {"shot_date": "2024-01-01", "guns": [{"firearm_id": gun["id"], "rounds": 40}]})
    create_range_day(conn, {"shot_date": "2024-01-02", "guns": [{"firearm_id": gun["id"], "rounds": 60}]})
    before = get_firearm(conn, gun["id"])
    assert before["lifetime_rounds"] == 100
    assert before["rounds_since_cleaning"] == 100
    assert before["cleaning_due"] is True

    cleaned = add_cleaning(conn, gun["id"], {"cleaned_at": "2024-01-02"}, "2024-01-02")
    assert cleaned["lifetime_rounds"] == 100
    assert cleaned["rounds_since_cleaning"] == 0
    assert cleaned["cleaning_due"] is False

    create_range_day(conn, {"shot_date": "2024-01-03", "guns": [{"firearm_id": gun["id"], "rounds": 25}]})
    after = get_firearm(conn, gun["id"])
    assert after["lifetime_rounds"] == 125
    assert after["rounds_since_cleaning"] == 25
    assert after["last_fired"] == "2024-01-03"


def test_failed_range_day_does_not_leave_a_row(conn):
    gun = _gun(conn)
    with pytest.raises(BadInput):
        create_range_day(
            conn,
            {"shot_date": "2024-05-01", "guns": [{"firearm_id": gun["id"], "rounds": 5}, {"firearm_id": 999, "rounds": 1}]},
        )
    assert list_range_days(conn) == []


def test_location_history_and_delete_guard(conn):
    home = create_location(conn, {"name": "Main safe"})
    truck = create_location(conn, {"name": "Truck"})
    gun = _gun(conn, location_id=home["id"])
    assert gun["location_history"][0]["to_name"] == "Main safe"
    moved = update_firearm(
        conn,
        gun["id"],
        {"location_id": truck["id"], "moved_at": "2024-06-01", "location_note": "range trip"},
        "2024-06-02",
    )
    assert moved["location_name"] == "Truck"
    assert moved["location_history"][0]["from_name"] == "Main safe"
    assert moved["location_history"][0]["to_name"] == "Truck"
    assert moved["location_history"][0]["notes"] == "range trip"
    delete_location(conn, home["id"])
    with pytest.raises(Conflict):
        delete_location(conn, truck["id"])


def test_serial_is_stored_exactly(conn):
    gun = _gun(conn, serial="AbC-12 9")
    assert get_firearm(conn, gun["id"])["serial"] == "AbC-12 9"


def test_license_window_boundaries():
    today = date(2026, 6, 1)
    soon = license_timing((today + timedelta(days=90)).isoformat(), today, 90)
    later = license_timing((today + timedelta(days=91)).isoformat(), today, 90)
    overdue = license_timing((today - timedelta(days=1)).isoformat(), today, 90)
    assert soon["expiring_soon"] is True
    assert soon["days_until_expiration"] == 90
    assert later["expiring_soon"] is False
    assert overdue["expired"] is True
    assert overdue["expiring_soon"] is True
    assert license_timing(None, today, 90)["days_until_expiration"] is None


def test_suggestions_include_saved_caliber(conn):
    _gun(conn, caliber="10mm Auto")
    values = suggestions(conn, "caliber")
    assert "9mm" in values
    assert "10mm Auto" in values
    create_license(conn, {"doc_type": "CCW", "license_number": "N-1"}, date(2026, 1, 1), 90)
    with pytest.raises(BadInput):
        suggestions(conn, "nope")
