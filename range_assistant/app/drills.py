"""Shot timer drills: the built-in drill library, custom drills, timed runs and personal bests.

The timer itself runs in the browser (start beep, par beeps, shot detection). This module
stores what comes back: one row per run with the total time, the time of every shot after
the beep, a score, the gun, and the range day it belongs to.

A run saved while Range Mode is live carries the session id. When the session ends and
becomes a range day, its runs are pointed at that range day (see sessions.end_session).

Personal bests are worked out per drill, per gun and overall:
- best_by "time": the lowest time. When the drill has a top score, only runs that hit it
  (or have no score entered) count, so a fast run with misses is not a best.
- best_by "score": the highest score, then the lower time.
- best_by "hit_factor": the highest score per second (El Presidente style).
"""

from __future__ import annotations

import json
import re
import sqlite3
from itertools import pairwise

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.rounds import local_now_naive
from app.validate import clean_text, parse_int

BEST_BY = ("time", "score", "hit_factor")
FREE_KEY = "free"
MAX_TIME_MS = 60 * 60 * 1000
MAX_SHOTS = 200
MAX_SCORE = 10_000
_CLIENT_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_RUN_AT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$")

# Built-in drills. The keys match the Range Guide's drill items, so the guide can link to the timer.
BUILTIN: tuple[dict, ...] = (
    {
        "key": "drill.bill",
        "name": "Bill Drill",
        "summary": "Six shots on one target, as fast as you can keep them in the A-zone.",
        "shots": 6,
        "par_ms": None,
        "max_score": 6,
        "score_label": "Hits in the A-zone",
        "best_by": "time",
        "distance": "7 yd",
    },
    {
        "key": "drill.elpres",
        "name": "El Presidente",
        "summary": "Three targets, start facing away. Turn, two on each, reload, two on each again.",
        "shots": 12,
        "par_ms": None,
        "max_score": 60,
        "score_label": "Points (A 5, C 3, D 1)",
        "best_by": "hit_factor",
        "distance": "10 yd",
    },
    {
        "key": "drill.dot",
        "name": "Dot Torture",
        "summary": "Fifty shots on ten dots. Score one point per dot hit. The time is optional.",
        "shots": 50,
        "par_ms": None,
        "max_score": 50,
        "score_label": "Dots hit",
        "best_by": "score",
        "distance": "3 yd",
    },
)
BUILTIN_KEYS = tuple(item["key"] for item in BUILTIN)
FREE = {
    "key": FREE_KEY,
    "name": "Free timer",
    "summary": "Just the timer: a start beep, your shots and splits, no drill.",
    "shots": None,
    "par_ms": None,
    "max_score": None,
    "score_label": "Hits",
    "best_by": "time",
    "distance": "",
}


def _builtin(key: str) -> dict | None:
    if key == FREE_KEY:
        return dict(FREE)
    for item in BUILTIN:
        if item["key"] == key:
            return dict(item)
    return None


def _custom_dict(row: sqlite3.Row) -> dict:
    return {
        "key": f"custom:{row['id']}",
        "id": row["id"],
        "name": row["name"],
        "summary": row["notes"],
        "notes": row["notes"],
        "shots": row["shots"],
        "par_ms": row["par_ms"],
        "max_score": row["max_score"],
        "score_label": row["score_label"],
        "best_by": row["best_by"],
        "distance": "",
        "custom": True,
    }


def _require_drill(conn: sqlite3.Connection, drill_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM drills WHERE id = ?", (drill_id,)).fetchone()
    if row is None:
        raise NotFound("Drill not found")
    return row


def _resolve(conn: sqlite3.Connection, key) -> tuple[str, int | None, dict]:
    """A drill key ("drill.bill", "free" or "custom:3") to (stored key, custom id, drill)."""
    if not isinstance(key, str) or not key:
        key = FREE_KEY
    found = _builtin(key)
    if found is not None:
        return key, None, found
    if key.startswith("custom:") and key[7:].isdigit():
        row = _require_drill(conn, int(key[7:]))
        return "", row["id"], _custom_dict(row)
    raise BadInput("Unknown drill")


# --- custom drills -------------------------------------------------------------

def _drill_fields(data: dict, partial: bool) -> dict:
    if not isinstance(data, dict):
        raise BadInput("Send the drill as an object")
    out: dict = {}
    if not partial or "name" in data:
        out["name"] = clean_text(data.get("name"), "Drill name", 80, required=True)
    if not partial or "notes" in data:
        out["notes"] = clean_text(data.get("notes"), "Notes", 1000)
    for field, label, top in (("shots", "Shots", MAX_SHOTS), ("max_score", "Top score", MAX_SCORE)):
        if not partial or field in data:
            value = parse_int(data.get(field), label, minimum=1, required=False)
            if value is not None and value > top:
                raise BadInput(f"{label} is too large")
            out[field] = value
    if not partial or "par_ms" in data:
        value = parse_int(data.get("par_ms"), "Par time", minimum=1, required=False)
        if value is not None and value > MAX_TIME_MS:
            raise BadInput("Par time is too long")
        out["par_ms"] = value
    if not partial or "score_label" in data:
        out["score_label"] = clean_text(data.get("score_label"), "Score label", 40) or "Hits"
    if not partial or "best_by" in data:
        best_by = data.get("best_by") or "time"
        if best_by not in BEST_BY:
            raise BadInput("Best by must be time, score or hit_factor")
        out["best_by"] = best_by
    if not partial and out["best_by"] == "hit_factor" and out["max_score"] is None:
        raise BadInput("A hit factor drill needs a top score")
    return out


def create_drill(conn: sqlite3.Connection, data: dict) -> dict:
    fields = _drill_fields(data, partial=False)
    now = utcnow_iso()
    with transaction(conn):
        cur = conn.execute(
            """INSERT INTO drills (name, notes, shots, par_ms, max_score, score_label, best_by, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (fields["name"], fields["notes"], fields["shots"], fields["par_ms"], fields["max_score"], fields["score_label"], fields["best_by"], now, now),
        )
    return _custom_dict(_require_drill(conn, cur.lastrowid))


def update_drill(conn: sqlite3.Connection, drill_id: int, data: dict) -> dict:
    _require_drill(conn, drill_id)
    fields = _drill_fields(data, partial=True)
    if fields:
        sets = ", ".join(f"{column} = ?" for column in fields)
        with transaction(conn):
            conn.execute(f"UPDATE drills SET {sets}, updated_at = ? WHERE id = ?", (*fields.values(), utcnow_iso(), drill_id))
    return _custom_dict(_require_drill(conn, drill_id))


def delete_drill(conn: sqlite3.Connection, drill_id: int) -> None:
    """Removes the drill. Its runs stay (with their name) but no longer count toward a best."""
    _require_drill(conn, drill_id)
    with transaction(conn):
        conn.execute("DELETE FROM drills WHERE id = ?", (drill_id,))


def list_drills(conn: sqlite3.Connection) -> dict:
    """Built-in drills, then custom drills, each with its overall best."""
    drills = [dict(item) for item in BUILTIN]
    drills += [_custom_dict(row) for row in conn.execute("SELECT * FROM drills ORDER BY name COLLATE NOCASE, id")]
    for drill in drills:
        drill["best"] = best_for(conn, drill, None)
        drill["runs"] = _run_count(conn, drill)
    return {"drills": drills, "free": dict(FREE)}


def _run_count(conn: sqlite3.Connection, drill: dict) -> int:
    where, args = _drill_where(drill)
    return int(conn.execute(f"SELECT COUNT(*) FROM drill_runs WHERE {where}", args).fetchone()[0])


# --- runs ----------------------------------------------------------------------

def _gun_label(conn: sqlite3.Connection, firearm_id: int | None) -> str:
    if firearm_id is None:
        return ""
    row = conn.execute("SELECT make, model, is_loaner FROM firearms WHERE id = ?", (firearm_id,)).fetchone()
    if row is None:
        return ""
    name = " ".join(part for part in (row["make"], row["model"]) if part) or "Firearm"
    return f"{name} (loaner)" if row["is_loaner"] else name


def _hit_factor(score, time_ms) -> float | None:
    if score is None or not time_ms:
        return None
    return round(score / (time_ms / 1000), 4)


def _splits(shots: list[int]) -> list[int]:
    return [later - earlier for earlier, later in pairwise(shots)]


def _run_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    try:
        shots = [int(value) for value in json.loads(row["shots_ms"] or "[]")]
    except (ValueError, TypeError):
        shots = []
    key = row["drill_key"] or (f"custom:{row['drill_id']}" if row["drill_id"] is not None else "")
    return {
        "id": row["id"],
        "drill_key": key,
        "drill_id": row["drill_id"],
        "drill_name": row["drill_name"],
        "firearm_id": row["firearm_id"],
        "firearm_label": _gun_label(conn, row["firearm_id"]),
        "range_day_id": row["range_day_id"],
        "session_id": row["session_id"],
        "time_ms": row["time_ms"],
        "shots_ms": shots,
        "shot_count": len(shots),
        "first_shot_ms": shots[0] if shots else None,
        "splits_ms": _splits(shots),
        "score": row["score"],
        "max_score": row["max_score"],
        "par_ms": row["par_ms"],
        "best_by": row["best_by"],
        "hit_factor": _hit_factor(row["score"], row["time_ms"]),
        "distance": row["distance"],
        "notes": row["notes"],
        "run_at": row["run_at"],
    }


def _require_run(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM drill_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFound("Drill run not found")
    return row


def _parse_shots(raw) -> list[int]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise BadInput("Shot times must be a list")
    if len(raw) > MAX_SHOTS:
        raise BadInput("Too many shots in one run")
    shots: list[int] = []
    for value in raw:
        number = parse_int(value, "Shot time", minimum=0)
        if number > MAX_TIME_MS:
            raise BadInput("A shot time is too long")
        if shots and number < shots[-1]:
            raise BadInput("Shot times must be in order")
        shots.append(number)
    return shots


def _parse_time(raw, label: str) -> int | None:
    value = parse_int(raw, label, minimum=0, required=False)
    if value is not None and value > MAX_TIME_MS:
        raise BadInput(f"{label} is too long")
    return value


def _check_gun(conn: sqlite3.Connection, raw) -> int | None:
    firearm_id = parse_int(raw, "Firearm", minimum=1, required=False)
    if firearm_id is not None and conn.execute("SELECT 1 FROM firearms WHERE id = ?", (firearm_id,)).fetchone() is None:
        raise NotFound("Firearm not found")
    return firearm_id


def _score(raw, max_score: int | None) -> int | None:
    score = parse_int(raw, "Score", minimum=0, required=False)
    if score is not None and (score > MAX_SCORE or (max_score is not None and score > max_score)):
        raise BadInput(f"Score can't be more than {max_score if max_score is not None else MAX_SCORE}")
    return score


def create_run(conn: sqlite3.Connection, data: dict) -> dict:
    """Save one timed run. A retry with the same client_id returns the first save."""
    if not isinstance(data, dict):
        raise BadInput("Send the run as an object")
    client_id = data.get("client_id") or None
    if client_id is not None and (not isinstance(client_id, str) or not _CLIENT_ID.match(client_id)):
        raise BadInput("The run id is not valid")
    if client_id is not None:
        seen = conn.execute("SELECT * FROM drill_runs WHERE client_id = ?", (client_id,)).fetchone()
        if seen is not None:
            return {**_run_dict(conn, seen), "already": True, "personal_best": None}
    drill_key, drill_id, drill = _resolve(conn, data.get("drill_key"))
    shots = _parse_shots(data.get("shots_ms"))
    time_ms = _parse_time(data.get("time_ms"), "Time")
    if time_ms is None and shots:
        time_ms = shots[-1]
    if time_ms is not None and shots and shots[-1] > time_ms:
        raise BadInput("A shot comes after the end of the run")
    par_ms = _parse_time(data.get("par_ms"), "Par time")
    if par_ms is None:
        par_ms = drill["par_ms"]
    score = _score(data.get("score"), drill["max_score"])
    firearm_id = _check_gun(conn, data.get("firearm_id"))
    distance = clean_text(data.get("distance"), "Distance", 30)
    notes = clean_text(data.get("notes"), "Notes", 1000)
    run_at = data.get("run_at") or local_now_naive()
    if not isinstance(run_at, str) or not _RUN_AT.match(run_at):
        raise BadInput("Run time must be YYYY-MM-DDTHH:MM")
    if len(run_at) == 16:
        run_at += ":00"

    session_id = parse_int(data.get("session_id"), "Range session", minimum=1, required=False)
    range_day_id = parse_int(data.get("range_day_id"), "Range day", minimum=1, required=False)
    if session_id is not None:
        session = conn.execute("SELECT status, range_day_id FROM range_sessions WHERE id = ?", (session_id,)).fetchone()
        if session is None:
            raise NotFound("Range session not found")
        # A session that already ended (the run was queued offline) has its range day by now.
        if session["range_day_id"] and range_day_id is None:
            range_day_id = session["range_day_id"]
    if range_day_id is not None and conn.execute("SELECT 1 FROM range_days WHERE id = ?", (range_day_id,)).fetchone() is None:
        raise NotFound("Range day not found")
    if time_ms is None and score is None:
        raise BadInput("Nothing to save yet. Run the timer or enter a score.")

    before = best_for(conn, drill, firearm_id) if drill_key != FREE_KEY else None
    before_all = best_for(conn, drill, None) if drill_key != FREE_KEY else None
    with transaction(conn):
        cur = conn.execute(
            """INSERT INTO drill_runs (client_id, drill_key, drill_id, drill_name, firearm_id, range_day_id, session_id,
                   time_ms, shots_ms, score, max_score, par_ms, best_by, distance, notes, run_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (client_id, drill_key, drill_id, drill["name"], firearm_id, range_day_id, session_id, time_ms, json.dumps(shots),
             score, drill["max_score"], par_ms, drill["best_by"], distance or drill.get("distance", ""), notes, run_at, utcnow_iso()),
        )
    run = _run_dict(conn, _require_run(conn, cur.lastrowid))
    run["personal_best"] = None
    if drill_key != FREE_KEY and _counts(run, drill):
        gun_best = firearm_id is not None and _better(run, before, drill["best_by"])
        all_best = _better(run, before_all, drill["best_by"])
        if gun_best or all_best:
            run["personal_best"] = {"gun": gun_best, "overall": all_best, "previous": before if gun_best else before_all}
    return run


def update_run(conn: sqlite3.Connection, run_id: int, data: dict) -> dict:
    row = _require_run(conn, run_id)
    if not isinstance(data, dict):
        raise BadInput("Send the changes as an object")
    fields: dict = {}
    if "score" in data:
        fields["score"] = _score(data.get("score"), row["max_score"])
    if "firearm_id" in data:
        fields["firearm_id"] = _check_gun(conn, data.get("firearm_id"))
    if "distance" in data:
        fields["distance"] = clean_text(data.get("distance"), "Distance", 30)
    if "notes" in data:
        fields["notes"] = clean_text(data.get("notes"), "Notes", 1000)
    if "time_ms" in data:
        time_ms = _parse_time(data.get("time_ms"), "Time")
        shots = json.loads(row["shots_ms"] or "[]")
        if time_ms is not None and shots and shots[-1] > time_ms:
            raise BadInput("A shot comes after the end of the run")
        fields["time_ms"] = time_ms
    if fields:
        sets = ", ".join(f"{column} = ?" for column in fields)
        with transaction(conn):
            conn.execute(f"UPDATE drill_runs SET {sets} WHERE id = ?", (*fields.values(), run_id))
    return _run_dict(conn, _require_run(conn, run_id))


def delete_run(conn: sqlite3.Connection, run_id: int) -> None:
    _require_run(conn, run_id)
    with transaction(conn):
        conn.execute("DELETE FROM drill_runs WHERE id = ?", (run_id,))


def list_runs(conn: sqlite3.Connection, *, range_day_id=None, firearm_id=None, session_id=None, drill_key=None, limit=50) -> list[dict]:
    where, args = ["1 = 1"], []
    for column, raw in (("range_day_id", range_day_id), ("firearm_id", firearm_id), ("session_id", session_id)):
        if raw is not None:
            where.append(f"{column} = ?")
            args.append(parse_int(raw, column, minimum=1))
    if drill_key:
        _key, _id, drill = _resolve(conn, drill_key)
        clause, extra = _drill_where(drill)
        where.append(clause)
        args += extra
    count = max(1, min(parse_int(limit, "Limit", minimum=1), 500))
    rows = conn.execute(
        f"SELECT * FROM drill_runs WHERE {' AND '.join(where)} ORDER BY run_at DESC, id DESC LIMIT ?", (*args, count)
    ).fetchall()
    return [_run_dict(conn, row) for row in rows]


def attach_session_runs(conn: sqlite3.Connection, session_id: int, range_day_id: int) -> None:
    """Called inside end_session's transaction: the session's runs now belong to its range day."""
    conn.execute("UPDATE drill_runs SET range_day_id = ? WHERE session_id = ? AND range_day_id IS NULL", (range_day_id, session_id))


# --- personal bests ------------------------------------------------------------

def _drill_where(drill: dict) -> tuple[str, list]:
    if drill.get("custom"):
        return "drill_id = ?", [drill["id"]]
    return "drill_key = ?", [drill["key"]]


def _counts(run: dict, drill: dict) -> bool:
    """Whether a run can be a best at all."""
    best_by = drill["best_by"]
    if best_by == "time":
        if run["time_ms"] is None:
            return False
        top = drill["max_score"]
        return top is None or run["score"] is None or run["score"] >= top
    if best_by == "score":
        return run["score"] is not None
    return run["hit_factor"] is not None


def _rank(run: dict, best_by: str) -> tuple:
    """Smaller is better."""
    big = MAX_TIME_MS + 1
    if best_by == "time":
        return (run["time_ms"], run["id"])
    if best_by == "score":
        return (-run["score"], run["time_ms"] if run["time_ms"] is not None else big, run["id"])
    return (-run["hit_factor"], run["id"])


def _better(run: dict, best: dict | None, best_by: str) -> bool:
    return best is None or _rank(run, best_by)[:-1] < _rank(best, best_by)[:-1]


def best_for(conn: sqlite3.Connection, drill: dict, firearm_id: int | None) -> dict | None:
    """The best run for a drill, for one gun or (firearm_id None) any gun."""
    where, args = _drill_where(drill)
    if firearm_id is not None:
        where += " AND firearm_id = ?"
        args = [*args, firearm_id]
    runs = [_run_dict(conn, row) for row in conn.execute(f"SELECT * FROM drill_runs WHERE {where}", args)]
    runs = [run for run in runs if _counts(run, drill)]
    if not runs:
        return None
    return min(runs, key=lambda run: _rank(run, drill["best_by"]))


def bests_for_gun(conn: sqlite3.Connection, firearm_id: int) -> list[dict]:
    """Every drill this gun has a best in, for the firearm page."""
    if conn.execute("SELECT 1 FROM firearms WHERE id = ?", (firearm_id,)).fetchone() is None:
        raise NotFound("Firearm not found")
    out = []
    for drill in list_drills(conn)["drills"]:
        best = best_for(conn, drill, firearm_id)
        if best is not None:
            out.append({"drill_key": drill["key"], "drill_name": drill["name"], "best_by": drill["best_by"],
                        "score_label": drill["score_label"], "max_score": drill["max_score"], "best": best})
    return out

