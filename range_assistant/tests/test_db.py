import sqlite3
from datetime import date, timedelta

import pytest

from app.db import Migration, connect, current_version, migrate
from app.errors import BadInput, Conflict
from app.rounds import happened_after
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
    v1 = [step for step in _all_migrations() if step.version == 1]
    assert migrate(connection, backups, migrations=v1) == 1
    assert migrate(connection, backups, migrations=v1) == 1
    assert current_version(connection) == 1
    assert not backups.exists() or not list(backups.glob("pre-migrate-*.db"))

    connection.execute(
        "INSERT INTO locations (name, sort_order, created_at) VALUES ('Safe', 0, 'now')"
    )
    connection.execute(
        """
        INSERT INTO firearms (make, model, created_at, updated_at)
        VALUES ('Glock', '19', '2024-06-01T07:00:00+00:00', '2024-06-01T07:00:00+00:00')
        """
    )
    connection.execute(
        """
        INSERT INTO range_days (shot_date, location, weather, notes, created_at, updated_at)
        VALUES ('2024-06-01', '', '', '', '2024-06-01T08:00:00+00:00', '2024-06-01T08:00:00+00:00')
        """
    )
    connection.execute(
        "INSERT INTO range_day_firearms (range_day_id, firearm_id, rounds) VALUES (1, 1, 40)"
    )
    connection.execute(
        """
        INSERT INTO cleanings (firearm_id, cleaned_at, notes, created_at)
        VALUES (1, '2024-06-01', '', '2024-06-01T09:00:00+00:00')
        """
    )
    nxt = max(step.version for step in _all_migrations()) + 1
    extra = Migration(nxt, lambda db: db.execute("ALTER TABLE locations ADD COLUMN note TEXT"))
    assert migrate(connection, backups, migrations=[*_all_migrations(), extra]) == nxt

    copies = list(backups.glob("pre-migrate-v1-*.db"))
    assert len(copies) == 1
    saved = sqlite3.connect(copies[0])
    saved_columns = [row[1] for row in saved.execute("PRAGMA table_info(range_days)")]
    assert "shot_at" not in saved_columns
    assert saved.execute("SELECT shot_date FROM range_days").fetchone()[0] == "2024-06-01"
    assert saved.execute("SELECT name FROM locations").fetchone()[0] == "Safe"
    saved.close()

    shot = connection.execute("SELECT shot_at, time_explicit FROM range_days").fetchone()
    assert shot["shot_at"] == "2024-06-01T00:00:00"
    assert shot["time_explicit"] == 0
    cleaned = connection.execute("SELECT cleaned_at, time_explicit FROM cleanings").fetchone()
    assert cleaned["cleaned_at"] == "2024-06-01T00:00:00"
    assert cleaned["time_explicit"] == 0
    # Date-only, and the range day was logged before the cleaning.
    assert get_firearm(connection, 1)["rounds_since_cleaning"] == 0
    live_columns = [row[1] for row in connection.execute("PRAGMA table_info(locations)")]
    assert "note" in live_columns
    assert migrate(connection, backups) == nxt
    connection.close()


def _all_migrations():
    from app.db import MIGRATIONS

    return list(MIGRATIONS)


def _gun(conn, **extra):
    payload = {"make": "Glock", "model": "19", "serial": "ABC123", "caliber": "9mm"}
    payload.update(extra)
    return create_firearm(conn, payload, "2024-01-01")


def _stamp(conn, table, row_id, created_at):
    conn.execute(f"UPDATE {table} SET created_at = ? WHERE id = ?", (created_at, row_id))


def test_same_day_without_times_uses_log_order(conn):
    gun = _gun(conn, cleaning_interval=10)
    earlier = create_range_day(
        conn, {"shot_date": "2024-05-05", "guns": [{"firearm_id": gun["id"], "rounds": 20}]}
    )
    _stamp(conn, "range_days", earlier["id"], "2024-05-05T08:00:00+00:00")
    add_cleaning(conn, gun["id"], {"cleaned_at": "2024-05-05"}, "2024-05-05")
    cleaning_id = get_firearm(conn, gun["id"])["cleanings"][0]["id"]
    _stamp(conn, "cleanings", cleaning_id, "2024-05-05T12:00:00+00:00")
    # Logged before the cleaning, so these rounds are already covered.
    assert get_firearm(conn, gun["id"])["rounds_since_cleaning"] == 0

    later = create_range_day(
        conn, {"shot_date": "2024-05-05", "guns": [{"firearm_id": gun["id"], "rounds": 7}]}
    )
    _stamp(conn, "range_days", later["id"], "2024-05-05T18:00:00+00:00")
    after_log = get_firearm(conn, gun["id"])
    assert after_log["rounds_since_cleaning"] == 7
    assert after_log["cleaning_due"] is False

    create_range_day(conn, {"shot_date": "2024-05-04", "guns": [{"firearm_id": gun["id"], "rounds": 5}]})
    create_range_day(conn, {"shot_date": "2024-05-06", "guns": [{"firearm_id": gun["id"], "rounds": 9}]})
    finished = get_firearm(conn, gun["id"])
    assert finished["lifetime_rounds"] == 41
    assert finished["rounds_since_cleaning"] == 16
    assert finished["cleaning_due"] is True


def test_same_day_explicit_times(conn):
    gun = _gun(conn, cleaning_interval=100)
    create_range_day(
        conn,
        {
            "shot_date": "2024-04-01",
            "shot_time": "10:00",
            "guns": [{"firearm_id": gun["id"], "rounds": 30}],
        },
    )
    add_cleaning(
        conn,
        gun["id"],
        {"cleaned_at": "2024-04-01", "cleaned_time": "18:00"},
        "2024-04-01",
    )
    before = get_firearm(conn, gun["id"])
    assert before["rounds_since_cleaning"] == 0
    assert before["last_fired_time"] == "10:00"
    assert before["last_cleaned_time"] == "18:00"

    create_range_day(
        conn,
        {
            "shot_date": "2024-04-01",
            "shot_time": "19:30",
            "guns": [{"firearm_id": gun["id"], "rounds": 12}],
        },
    )
    after = get_firearm(conn, gun["id"])
    assert after["lifetime_rounds"] == 42
    assert after["rounds_since_cleaning"] == 12
    assert after["last_fired"].startswith("2024-04-01T19:30")


def test_happened_after_rules():
    cleaning = {
        "date": "2024-04-01",
        "at": "2024-04-01T00:00:00",
        "explicit": False,
        "created_at": "2024-04-01T12:00:00+00:00",
    }
    logged_before = {**cleaning, "created_at": "2024-04-01T08:00:00+00:00"}
    logged_after = {**cleaning, "created_at": "2024-04-01T18:00:00+00:00"}
    assert happened_after(logged_before, cleaning) is False
    assert happened_after(logged_after, cleaning) is True
    morning = {"date": "2024-04-01", "at": "2024-04-01T10:00:00", "explicit": True, "created_at": "z"}
    evening = {"date": "2024-04-01", "at": "2024-04-01T18:00:00", "explicit": True, "created_at": "a"}
    assert happened_after(morning, evening) is False
    assert happened_after(evening, morning) is True
    next_day = {"date": "2024-04-02", "at": "2024-04-02T00:00:00", "explicit": False, "created_at": "a"}
    assert happened_after(next_day, evening) is True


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


def test_v3_database_upgrades_to_v4_without_losing_guns(tmp_path):
    database = tmp_path / "t.db"
    backups = tmp_path / "backups"
    connection = connect(database)
    upto3 = [step for step in _all_migrations() if step.version <= 3]
    assert migrate(connection, backups, migrations=upto3) == 3
    connection.execute(
        "INSERT INTO firearms (make, model, serial, created_at, updated_at) VALUES ('Ruger', '10/22', 'R-1', 'now', 'now')"
    )
    connection.commit()
    assert migrate(connection, backups) >= 4
    assert list(backups.glob("pre-migrate-v3-*.db"))
    row = connection.execute("SELECT make, serial, status FROM firearms").fetchone()
    assert tuple(row) == ("Ruger", "R-1", "owned")
    assert connection.execute("SELECT COUNT(*) FROM accessories").fetchone()[0] == 0
    connection.close()
