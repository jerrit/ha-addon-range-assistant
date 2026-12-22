"""SQLite connection, migrations, and pre-migration backups.

synchronous=FULL plus the backup API is deliberate: the collection, serials,
and photo index have to survive a crash or an add-on update.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);

CREATE TABLE locations (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL COLLATE NOCASE UNIQUE,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE firearms (
  id INTEGER PRIMARY KEY,
  make TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  caliber TEXT NOT NULL DEFAULT '',
  serial TEXT NOT NULL DEFAULT '',
  firearm_type TEXT NOT NULL DEFAULT '',
  purchase_date TEXT,
  purchase_price_cents INTEGER,
  purchased_from TEXT NOT NULL DEFAULT '',
  current_value_cents INTEGER,
  notes TEXT NOT NULL DEFAULT '',
  location_id INTEGER REFERENCES locations(id) ON DELETE RESTRICT,
  cleaning_interval INTEGER CHECK (cleaning_interval IS NULL OR cleaning_interval > 0),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK (length(make) > 0 OR length(model) > 0)
);

CREATE TABLE firearm_serials (
  id INTEGER PRIMARY KEY,
  firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  serial TEXT NOT NULL,
  sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE photos (
  id INTEGER PRIMARY KEY,
  owner_type TEXT NOT NULL,
  owner_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  filename TEXT NOT NULL,
  original_name TEXT NOT NULL DEFAULT '',
  content_type TEXT NOT NULL DEFAULT '',
  caption TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE location_history (
  id INTEGER PRIMARY KEY,
  firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
  from_location_id INTEGER,
  to_location_id INTEGER,
  from_name TEXT NOT NULL DEFAULT '',
  to_name TEXT NOT NULL DEFAULT '',
  moved_at TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE range_days (
  id INTEGER PRIMARY KEY,
  shot_date TEXT NOT NULL,
  location TEXT NOT NULL DEFAULT '',
  weather TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE range_day_firearms (
  id INTEGER PRIMARY KEY,
  range_day_id INTEGER NOT NULL REFERENCES range_days(id) ON DELETE CASCADE,
  firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
  rounds INTEGER NOT NULL CHECK (rounds >= 0),
  UNIQUE (range_day_id, firearm_id)
);

CREATE TABLE cleanings (
  id INTEGER PRIMARY KEY,
  firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
  cleaned_at TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE licenses (
  id INTEGER PRIMARY KEY,
  doc_type TEXT NOT NULL,
  issuing_state TEXT NOT NULL DEFAULT '',
  license_number TEXT NOT NULL DEFAULT '',
  holder_name TEXT NOT NULL DEFAULT '',
  issue_date TEXT,
  expiration_date TEXT,
  notes TEXT NOT NULL DEFAULT '',
  firearm_id INTEGER REFERENCES firearms(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX idx_firearms_location ON firearms(location_id);
CREATE INDEX idx_serials_firearm ON firearm_serials(firearm_id);
CREATE INDEX idx_photos_owner ON photos(owner_type, owner_id, kind);
CREATE INDEX idx_history_firearm ON location_history(firearm_id, moved_at);
CREATE INDEX idx_range_days_date ON range_days(shot_date);
CREATE INDEX idx_rdf_firearm ON range_day_firearms(firearm_id);
CREATE INDEX idx_rdf_day ON range_day_firearms(range_day_id);
CREATE INDEX idx_cleanings_firearm ON cleanings(firearm_id, cleaned_at);
CREATE INDEX idx_licenses_firearm ON licenses(firearm_id);
CREATE INDEX idx_licenses_exp ON licenses(expiration_date);
"""


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class Migration:
    def __init__(self, version: int, apply: Callable[[sqlite3.Connection], None]):
        self.version = version
        self.apply = apply


def _apply_v1(conn: sqlite3.Connection) -> None:
    for statement in SCHEMA_SQL.split(";"):
        sql = statement.strip()
        if sql:
            conn.execute(sql)


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _apply_v2(conn: sqlite3.Connection) -> None:
    """Give range days and cleanings a timestamp.

    Older rows only had a calendar date. Those stay date-only: the clock is
    midnight as a placeholder and time_explicit is 0, so same-day order uses
    created_at instead of pretending a time was entered.
    """
    range_columns = _column_names(conn, "range_days")
    if "shot_at" not in range_columns:
        conn.execute("ALTER TABLE range_days ADD COLUMN shot_at TEXT")
    if "time_explicit" not in range_columns:
        conn.execute(
            "ALTER TABLE range_days ADD COLUMN time_explicit INTEGER NOT NULL DEFAULT 0"
        )
    conn.execute(
        """
        UPDATE range_days
        SET shot_at = shot_date || 'T00:00:00',
            time_explicit = 0
        WHERE shot_at IS NULL OR shot_at = ''
        """
    )
    cleaning_columns = _column_names(conn, "cleanings")
    if "time_explicit" not in cleaning_columns:
        conn.execute(
            "ALTER TABLE cleanings ADD COLUMN time_explicit INTEGER NOT NULL DEFAULT 0"
        )
    conn.execute(
        """
        UPDATE cleanings
        SET cleaned_at = cleaned_at || 'T00:00:00',
            time_explicit = 0
        WHERE length(cleaned_at) = 10
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_range_days_shot_at ON range_days(shot_at)"
    )


def _apply_v3(conn: sqlite3.Connection) -> None:
    """Ammo inventory.

    On-hand is the sum of adjustments minus the rounds that range days say
    came from that ammo line, so editing or deleting a range day puts the
    rounds back on its own.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ammo (
          id INTEGER PRIMARY KEY,
          caliber TEXT NOT NULL DEFAULT '',
          brand TEXT NOT NULL DEFAULT '',
          load TEXT NOT NULL DEFAULT '',
          cost_per_round_cents INTEGER,
          location_id INTEGER REFERENCES locations(id) ON DELETE RESTRICT,
          low_stock_threshold INTEGER CHECK (low_stock_threshold IS NULL OR low_stock_threshold >= 0),
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ammo_adjustments (
          id INTEGER PRIMARY KEY,
          ammo_id INTEGER NOT NULL REFERENCES ammo(id) ON DELETE CASCADE,
          delta INTEGER NOT NULL,
          reason TEXT NOT NULL DEFAULT 'adjust',
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    if "ammo_id" not in _column_names(conn, "range_day_firearms"):
        conn.execute(
            "ALTER TABLE range_day_firearms ADD COLUMN ammo_id INTEGER REFERENCES ammo(id) ON DELETE SET NULL"
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ammo_adj ON ammo_adjustments(ammo_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rdf_ammo ON range_day_firearms(ammo_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ammo_location ON ammo(location_id)")


def _apply_v4(conn: sqlite3.Connection) -> None:
    """Ownership status with history, and accessories linked to firearms.

    Every existing firearm becomes 'owned'. Nothing is removed.
    """
    if "status" not in _column_names(conn, "firearms"):
        conn.execute("ALTER TABLE firearms ADD COLUMN status TEXT NOT NULL DEFAULT 'owned'")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS firearm_status_history (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          status TEXT NOT NULL,
          changed_on TEXT,
          counterparty TEXT NOT NULL DEFAULT '',
          price_cents INTEGER,
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS accessories (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL DEFAULT '',
          make TEXT NOT NULL DEFAULT '',
          model TEXT NOT NULL DEFAULT '',
          serial TEXT NOT NULL DEFAULT '',
          quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
          purchase_date TEXT,
          purchase_price_cents INTEGER,
          current_value_cents INTEGER,
          firearm_id INTEGER REFERENCES firearms(id) ON DELETE SET NULL,
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS accessory_moves (
          id INTEGER PRIMARY KEY,
          accessory_id INTEGER NOT NULL REFERENCES accessories(id) ON DELETE CASCADE,
          from_firearm_id INTEGER,
          to_firearm_id INTEGER,
          from_label TEXT NOT NULL DEFAULT '',
          to_label TEXT NOT NULL DEFAULT '',
          moved_at TEXT NOT NULL,
          notes TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_status_firearm ON firearm_status_history(firearm_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_accessories_firearm ON accessories(firearm_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_accessory_moves ON accessory_moves(accessory_id)")


def _apply_v5(conn: sqlite3.Connection) -> None:
    """Range Mode: magazines, quick buttons, live sessions, malfunctions."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(firearms)")}
    if "quick_buttons" not in columns:
        conn.execute("ALTER TABLE firearms ADD COLUMN quick_buttons TEXT")
    # Rounds fired before tracking started. Lifetime = prior + logged.
    if "prior_rounds" not in columns:
        conn.execute("ALTER TABLE firearms ADD COLUMN prior_rounds INTEGER NOT NULL DEFAULT 0 CHECK (prior_rounds >= 0)")
    if "prior_rounds_as_of" not in columns:
        conn.execute("ALTER TABLE firearms ADD COLUMN prior_rounds_as_of TEXT")
    if "prior_rounds_estimated" not in columns:
        conn.execute("ALTER TABLE firearms ADD COLUMN prior_rounds_estimated INTEGER NOT NULL DEFAULT 1")
    if "prior_since_cleaning" not in columns:
        conn.execute("ALTER TABLE firearms ADD COLUMN prior_since_cleaning INTEGER CHECK (prior_since_cleaning >= 0)")
    loc_columns = {row[1] for row in conn.execute("PRAGMA table_info(locations)")}
    if "kind" not in loc_columns:
        # Existing locations become 'other'; we don't guess what they are.
        conn.execute("ALTER TABLE locations ADD COLUMN kind TEXT NOT NULL DEFAULT 'other'")
    if "parent_location_id" not in loc_columns:
        conn.execute("ALTER TABLE locations ADD COLUMN parent_location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
          id INTEGER PRIMARY KEY,
          key TEXT NOT NULL UNIQUE,
          value TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS magazines (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          capacity INTEGER NOT NULL CHECK (capacity >= 1),
          label TEXT NOT NULL DEFAULT '',
          count INTEGER NOT NULL DEFAULT 1 CHECK (count >= 0),
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_sessions (
          id INTEGER PRIMARY KEY,
          status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'ended')),
          started_at TEXT NOT NULL,
          ended_at TEXT,
          location TEXT NOT NULL DEFAULT '',
          range_day_id INTEGER REFERENCES range_days(id) ON DELETE SET NULL,
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_session_guns (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL REFERENCES range_sessions(id) ON DELETE CASCADE,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          ammo_id INTEGER REFERENCES ammo(id) ON DELETE SET NULL,
          sort_order INTEGER NOT NULL DEFAULT 0,
          UNIQUE (session_id, firearm_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_session_taps (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL REFERENCES range_sessions(id) ON DELETE CASCADE,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          kind TEXT NOT NULL CHECK (kind IN ('rounds', 'malfunction')),
          delta INTEGER NOT NULL DEFAULT 0,
          malfunction_type TEXT NOT NULL DEFAULT '',
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS malfunctions (
          id INTEGER PRIMARY KEY,
          range_day_id INTEGER NOT NULL REFERENCES range_days(id) ON DELETE CASCADE,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          malfunction_type TEXT NOT NULL DEFAULT 'other',
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS firearm_notes (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          noted_on TEXT NOT NULL,
          body TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_firearm_notes ON firearm_notes(firearm_id)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS round_adjustments (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          rounds INTEGER NOT NULL,
          happened_on TEXT NOT NULL,
          happened_at TEXT NOT NULL,
          time_explicit INTEGER NOT NULL DEFAULT 0,
          reason TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_round_adjustments ON round_adjustments(firearm_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_magazines_firearm ON magazines(firearm_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_session_guns ON range_session_guns(session_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_session_taps ON range_session_taps(session_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_malfunctions_day ON malfunctions(range_day_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_malfunctions_firearm ON malfunctions(firearm_id)")


def _apply_v6(conn: sqlite3.Connection) -> None:
    """Magazine silhouettes: a style and a baseplate per magazine ('auto' infers)."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(magazines)")}
    if "style" not in columns:
        conn.execute("ALTER TABLE magazines ADD COLUMN style TEXT NOT NULL DEFAULT 'auto'")
    if "baseplate" not in columns:
        conn.execute("ALTER TABLE magazines ADD COLUMN baseplate TEXT NOT NULL DEFAULT 'auto'")


def _apply_v7(conn: sqlite3.Connection) -> None:
    """Maintenance: cleaning interval in days, parts with replacement history."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(firearms)")}
    if "cleaning_interval_days" not in columns:
        conn.execute("ALTER TABLE firearms ADD COLUMN cleaning_interval_days INTEGER CHECK (cleaning_interval_days >= 1)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS parts (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          name TEXT NOT NULL,
          interval_rounds INTEGER CHECK (interval_rounds >= 1),
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS part_installs (
          id INTEGER PRIMARY KEY,
          part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
          installed_on TEXT NOT NULL,
          installed_at_rounds INTEGER NOT NULL DEFAULT 0 CHECK (installed_at_rounds >= 0),
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_parts_firearm ON parts(firearm_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_part_installs_part ON part_installs(part_id)")


def _apply_v8(conn: sqlite3.Connection) -> None:
    """Wish list (with links) and per-firearm cleaning guide links. New tables only."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS wishlist (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          kind TEXT NOT NULL DEFAULT 'gun' CHECK (kind IN ('gun','optic','accessory','ammo','other')),
          make TEXT NOT NULL DEFAULT '',
          model TEXT NOT NULL DEFAULT '',
          caliber TEXT NOT NULL DEFAULT '',
          target_price_cents INTEGER CHECK (target_price_cents >= 0),
          seen_price_cents INTEGER CHECK (seen_price_cents >= 0),
          priority TEXT NOT NULL DEFAULT 'want' CHECK (priority IN ('must','want','someday')),
          sort_order INTEGER NOT NULL DEFAULT 0,
          notes TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'wanted' CHECK (status IN ('wanted','acquired')),
          acquired_on TEXT,
          acquired_as TEXT NOT NULL DEFAULT '',
          acquired_id INTEGER,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS wishlist_links (
          id INTEGER PRIMARY KEY,
          wish_id INTEGER NOT NULL REFERENCES wishlist(id) ON DELETE CASCADE,
          title TEXT NOT NULL DEFAULT '',
          url TEXT NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS firearm_guides (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          title TEXT NOT NULL DEFAULT '',
          url TEXT NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wishlist_status ON wishlist(status, priority, sort_order)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wishlist_links_wish ON wishlist_links(wish_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_firearm_guides_gun ON firearm_guides(firearm_id)")


def _add_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """ALTER TABLE ... ADD COLUMN only when the column is missing, so a rerun is harmless."""
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _apply_v11(conn: sqlite3.Connection) -> None:
    """Buddy's gun: a borrowed gun is a firearm row flagged as borrowed, so it reuses all range logic. Additive only."""
    _add_column(conn, "firearms", "is_loaner", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "firearms", "owner_name", "TEXT NOT NULL DEFAULT ''")
    # A wish list item made from a loaner remembers which loaner it came from.
    _add_column(conn, "wishlist", "loaner_id", "INTEGER")


def _apply_v10(conn: sqlite3.Connection) -> None:
    """Offline-safe Range Mode: remember each client event id so a retried tap, undo, or end is never applied twice. Additive only."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_session_events (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL REFERENCES range_sessions(id) ON DELETE CASCADE,
          client_id TEXT NOT NULL UNIQUE,
          kind TEXT NOT NULL CHECK (kind IN ('tap','undo','end')),
          tap_id INTEGER,
          target TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_session_events_session ON range_session_events(session_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_session_events_tap ON range_session_events(tap_id)")


def _apply_v9(conn: sqlite3.Connection) -> None:
    """Batteries, recall watch hits, and tracker fields. Additive only."""
    _add_column(conn, "accessories", "battery_type", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "accessories", "battery_changed_on", "TEXT")
    _add_column(conn, "accessories", "battery_interval_months", "INTEGER")
    for table in ("locations", "firearms", "wishlist"):
        _add_column(conn, table, "tracker_name", "TEXT NOT NULL DEFAULT ''")
        _add_column(conn, table, "tracker_type", "TEXT NOT NULL DEFAULT ''")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS battery_changes (
          id INTEGER PRIMARY KEY,
          accessory_id INTEGER NOT NULL REFERENCES accessories(id) ON DELETE CASCADE,
          changed_on TEXT NOT NULL,
          battery_type TEXT NOT NULL DEFAULT '',
          notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS recall_hits (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          source_id TEXT NOT NULL DEFAULT '',
          source_name TEXT NOT NULL DEFAULT '',
          url TEXT NOT NULL,
          title TEXT NOT NULL DEFAULT '',
          snippet TEXT NOT NULL DEFAULT '',
          fingerprint TEXT NOT NULL,
          first_seen TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','dismissed','not_mine')),
          notified INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT NOT NULL,
          UNIQUE (firearm_id, fingerprint)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_battery_changes_acc ON battery_changes(accessory_id, changed_on)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_recall_hits_status ON recall_hits(status, firearm_id)")


def _apply_v12(conn: sqlite3.Connection) -> None:
    """Needs attention: a gun row can be cleared (until something new comes up) or snoozed. Additive only."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS attention_dismissals (
          id INTEGER PRIMARY KEY,
          firearm_id INTEGER NOT NULL UNIQUE REFERENCES firearms(id) ON DELETE CASCADE,
          kind TEXT NOT NULL CHECK (kind IN ('clear','snooze')),
          reasons TEXT NOT NULL DEFAULT '[]',
          until TEXT,
          created_at TEXT NOT NULL
        )
        """
    )


def _apply_v13(conn: sqlite3.Connection) -> None:
    """Price watch on wish-list links: the last check, a price history and alerts. Additive only."""
    for column, ddl in (
        ("watch", "INTEGER NOT NULL DEFAULT 0"),
        ("price_status", "TEXT NOT NULL DEFAULT ''"),
        ("price_cents", "INTEGER"),
        ("price_currency", "TEXT NOT NULL DEFAULT ''"),
        ("in_stock", "INTEGER"),
        ("low_cents", "INTEGER"),
        ("checked_at", "TEXT"),
        ("fail_count", "INTEGER NOT NULL DEFAULT 0"),
        ("problem_alerted", "TEXT NOT NULL DEFAULT ''"),
        ("price_note", "TEXT NOT NULL DEFAULT ''"),
    ):
        _add_column(conn, "wishlist_links", column, ddl)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS price_history (
          id INTEGER PRIMARY KEY,
          link_id INTEGER NOT NULL REFERENCES wishlist_links(id) ON DELETE CASCADE,
          checked_at TEXT NOT NULL,
          price_cents INTEGER NOT NULL,
          in_stock INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS price_alerts (
          id INTEGER PRIMARY KEY,
          link_id INTEGER NOT NULL REFERENCES wishlist_links(id) ON DELETE CASCADE,
          kind TEXT NOT NULL,
          message TEXT NOT NULL DEFAULT '',
          price_cents INTEGER,
          created_at TEXT NOT NULL,
          seen INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_price_history_link ON price_history(link_id, checked_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_price_alerts_seen ON price_alerts(seen, link_id)")


def _apply_v14(conn: sqlite3.Connection) -> None:
    """Range Guide: planned range days with goals, to-dos, and a packing checklist. Additive only."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_plans (
          id INTEGER PRIMARY KEY,
          plan_date TEXT NOT NULL,
          location TEXT NOT NULL DEFAULT '',
          goals TEXT NOT NULL DEFAULT '',
          notes TEXT NOT NULL DEFAULT '',
          range_day_id INTEGER REFERENCES range_days(id) ON DELETE SET NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_plan_guns (
          id INTEGER PRIMARY KEY,
          plan_id INTEGER NOT NULL REFERENCES range_plans(id) ON DELETE CASCADE,
          firearm_id INTEGER NOT NULL REFERENCES firearms(id) ON DELETE CASCADE,
          sort_order INTEGER NOT NULL DEFAULT 0,
          UNIQUE (plan_id, firearm_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_plan_todos (
          id INTEGER PRIMARY KEY,
          plan_id INTEGER NOT NULL REFERENCES range_plans(id) ON DELETE CASCADE,
          kind TEXT NOT NULL DEFAULT 'todo' CHECK (kind IN ('drill','tip','todo')),
          title TEXT NOT NULL,
          detail TEXT NOT NULL DEFAULT '',
          source_key TEXT NOT NULL DEFAULT '',
          done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0,1)),
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS range_plan_checks (
          id INTEGER PRIMARY KEY,
          plan_id INTEGER NOT NULL REFERENCES range_plans(id) ON DELETE CASCADE,
          kind TEXT NOT NULL DEFAULT 'custom' CHECK (kind IN ('default','gun','mags','custom')),
          label TEXT NOT NULL,
          firearm_id INTEGER REFERENCES firearms(id) ON DELETE CASCADE,
          checked INTEGER NOT NULL DEFAULT 0 CHECK (checked IN (0,1)),
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL
        )
        """
    )
    _add_column(conn, "range_sessions", "plan_id", "INTEGER REFERENCES range_plans(id) ON DELETE SET NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_range_plans_date ON range_plans(plan_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_range_plan_guns_plan ON range_plan_guns(plan_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_range_plan_todos_plan ON range_plan_todos(plan_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_range_plan_checks_plan ON range_plan_checks(plan_id)")


def _apply_v15(conn: sqlite3.Connection) -> None:
    """Shot timer: custom drills and timed drill runs with splits, linked to a gun and a range day. Additive only."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS drills (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          notes TEXT NOT NULL DEFAULT '',
          shots INTEGER CHECK (shots IS NULL OR shots > 0),
          par_ms INTEGER CHECK (par_ms IS NULL OR par_ms > 0),
          max_score INTEGER CHECK (max_score IS NULL OR max_score > 0),
          score_label TEXT NOT NULL DEFAULT 'Hits',
          best_by TEXT NOT NULL DEFAULT 'time' CHECK (best_by IN ('time','score','hit_factor')),
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS drill_runs (
          id INTEGER PRIMARY KEY,
          client_id TEXT,
          drill_key TEXT NOT NULL DEFAULT '',
          drill_id INTEGER REFERENCES drills(id) ON DELETE SET NULL,
          drill_name TEXT NOT NULL,
          firearm_id INTEGER REFERENCES firearms(id) ON DELETE SET NULL,
          range_day_id INTEGER REFERENCES range_days(id) ON DELETE SET NULL,
          session_id INTEGER REFERENCES range_sessions(id) ON DELETE SET NULL,
          time_ms INTEGER CHECK (time_ms IS NULL OR time_ms >= 0),
          shots_ms TEXT NOT NULL DEFAULT '[]',
          score INTEGER CHECK (score IS NULL OR score >= 0),
          max_score INTEGER,
          par_ms INTEGER,
          best_by TEXT NOT NULL DEFAULT 'time' CHECK (best_by IN ('time','score','hit_factor')),
          distance TEXT NOT NULL DEFAULT '',
          notes TEXT NOT NULL DEFAULT '',
          run_at TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_drill_runs_client ON drill_runs(client_id) WHERE client_id IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_drill_runs_drill ON drill_runs(drill_key, drill_id, firearm_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_drill_runs_day ON drill_runs(range_day_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_drill_runs_session ON drill_runs(session_id)")


MIGRATIONS: list[Migration] = [
    Migration(1, _apply_v1),
    Migration(2, _apply_v2),
    Migration(3, _apply_v3),
    Migration(4, _apply_v4),
    Migration(5, _apply_v5),
    Migration(6, _apply_v6),
    Migration(7, _apply_v7),
    Migration(8, _apply_v8),
    Migration(9, _apply_v9),
    Migration(10, _apply_v10),
    Migration(11, _apply_v11),
    Migration(12, _apply_v12),
    Migration(13, _apply_v13),
    Migration(14, _apply_v14),
    Migration(15, _apply_v15),
]


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = FULL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def current_version(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if row is None:
        return 0
    value = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
    return int(value)


def backup_connection(conn: sqlite3.Connection, dest: Path) -> None:
    """Consistent copy, including anything still sitting in the WAL."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    out = sqlite3.connect(dest)
    try:
        conn.backup(out)
    finally:
        out.close()


def migrate(
    conn: sqlite3.Connection,
    backup_dir: Path,
    migrations: Sequence[Migration] | None = None,
) -> int:
    """Apply pending migrations. Copies the database first when it already has a schema."""
    steps = list(migrations if migrations is not None else MIGRATIONS)
    current = current_version(conn)
    pending = [step for step in steps if step.version > current]
    if not pending:
        return current
    if current > 0:
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        backup_connection(conn, backup_dir / f"pre-migrate-v{current}-{stamp}.db")
    for step in pending:
        with transaction(conn):
            step.apply(conn)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (step.version, utcnow_iso()),
            )
    return pending[-1].version


def prune_backups(backup_dir: Path, keep: int = 30) -> None:
    """Keep recent safety copies. The live database is never in this folder."""
    if not backup_dir.exists():
        return
    items = [
        path
        for path in backup_dir.iterdir()
        if path.name.startswith("pre-migrate-") or path.name.startswith("pre-import-")
    ]
    items.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    for old in items[keep:]:
        if old.is_dir():
            import shutil

            shutil.rmtree(old, ignore_errors=True)
        else:
            old.unlink(missing_ok=True)
