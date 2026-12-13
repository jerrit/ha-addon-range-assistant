"""Rule-based suggestions for the "Suggest" button on the plan create/edit page.

Local and deterministic: it reads the Range Guide text and the user's own data (guns, round
counts, cleaning intervals, malfunctions, ammo stock). Nothing is written here. The page shows
the suggestions in a sheet and applies the ones he keeps.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from app import range_guide
from app.features import states
from app.repository import get_firearm, list_ammo, list_firearms, round_stats
from app.validate import parse_date, parse_int

NEW_GUN_ROUNDS = 200  # fewer lifetime rounds than this counts as a new / barely used gun
CLEANING_SOON = 0.8  # 80% of the cleaning interval counts as "close"
RECENT_DAYS = 60  # malfunctions within this many days count as recent
STALE_DAYS = 60  # a gun not shot for this long is a candidate when no guns are chosen
BRING_ROUNDS = 100  # rounds to bring when a caliber is low
DRILLS = ("drill.dot", "drill.bill", "drill.5x5", "drill.group")


def _name(gun: dict) -> str:
    return " ".join(p for p in (gun.get("make"), gun.get("model")) if p) or "Firearm"


def _sug(sid: str, kind: str, title: str, *, value: str = "", detail: str = "", todo_kind: str = "todo",
         source_key: str = "", reason: str = "", firearm_id: int | None = None) -> dict:
    return {"id": sid, "kind": kind, "title": title, "value": value, "detail": detail, "todo_kind": todo_kind,
            "source_key": source_key, "reason": reason, "firearm_id": firearm_id}


def _last_shot(conn: sqlite3.Connection, firearm_id: int) -> str | None:
    row = conn.execute(
        """
        SELECT MAX(rd.shot_date) FROM range_day_firearms rdf JOIN range_days rd ON rd.id = rdf.range_day_id
        WHERE rdf.firearm_id = ? AND rdf.rounds > 0
        """,
        (firearm_id,),
    ).fetchone()
    return row[0] if row and row[0] else None


def _days_between(later: str, earlier: str) -> int:
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def _drill_for(conn: sqlite3.Connection, exclude_plan: int | None) -> str:
    """Rotate through the drill library: the one after the drill used on the latest plan (or range-day note)."""
    rows = conn.execute(
        "SELECT source_key FROM range_plan_todos WHERE source_key LIKE 'drill.%' AND (? IS NULL OR plan_id != ?) ORDER BY id DESC LIMIT 1",
        (exclude_plan, exclude_plan),
    ).fetchone()
    if rows and rows[0] in DRILLS:
        return DRILLS[(DRILLS.index(rows[0]) + 1) % len(DRILLS)]
    count = conn.execute("SELECT COUNT(*) FROM range_days").fetchone()[0]
    return DRILLS[count % len(DRILLS)]


def _gun_candidates(conn: sqlite3.Connection, today: str) -> list[tuple[int, dict, str]]:
    """Owned guns worth taking when none is chosen: not shot in a while, or cleaning due soon. Best first."""
    scored = []
    for gun in list_firearms(conn, "owned"):
        if gun.get("is_loaner"):
            continue
        last = _last_shot(conn, gun["id"])
        stats = round_stats(conn, gun["id"])
        interval = gun.get("cleaning_interval")
        score, why = 0, []
        if last is None:
            score += 3
            why.append("not shot yet")
        else:
            idle = _days_between(today, last)
            if idle >= STALE_DAYS:
                score += 2
                why.append(f"last shot {idle} days ago")
        if interval and stats["rounds_since_cleaning"] >= CLEANING_SOON * interval:
            score += 1
        if score:
            scored.append((score, gun, ", ".join(why) or "cleaning due soon"))
    scored.sort(key=lambda item: (-item[0], _name(item[1]).lower()))
    return [(s, g, w) for s, g, w in scored[:2]]


def suggest(conn: sqlite3.Connection, data: dict, today: str) -> dict:
    on = states(conn)
    today = parse_date(today, "Today", required=True)
    plan_id = parse_int(data.get("plan_id"), "Plan", minimum=1, required=False)
    ids: list[int] = []
    for raw in data.get("firearm_ids") or []:
        fid = parse_int(raw, "Firearm", minimum=1)
        if fid not in ids:
            ids.append(fid)
    out: list[dict] = []

    # --- fill empty fields ---
    if not str(data.get("location") or "").strip():
        row = conn.execute("SELECT location FROM range_days WHERE location != '' ORDER BY shot_at DESC, id DESC LIMIT 1").fetchone()
        if row:
            out.append(_sug("field.location", "field", f"Range: {row[0]}", value=row[0], reason="Your last-used range"))

    # --- guns ---
    if not ids:
        for _score, gun, why in _gun_candidates(conn, today):
            out.append(_sug(f"gun.{gun['id']}", "gun", f"Bring {_name(gun)}", reason=why.capitalize(), firearm_id=gun["id"]))
    guns = [get_firearm(conn, fid) for fid in ids]

    goals: list[str] = []
    ammo_lines = list_ammo(conn) if on.get("ammo", True) else []
    low_seen: set[str] = set()

    for gun in guns:
        name = _name(gun)
        fid = gun["id"]
        stats = round_stats(conn, fid)
        lifetime = int(stats.get("lifetime_rounds") or 0)

        if gun.get("is_loaner"):
            out.append(_sug(f"loaner.{fid}", "todo", f"Buddy / new shooter tips for {name}",
                            detail="Cover the four rules and range commands, show one thing at a time, keep it short and fun.",
                            source_key="newshooter.coach", reason="This is a loaner gun"))
            continue

        if lifetime < NEW_GUN_ROUNDS:
            out.append(_sug(f"newgun.check.{fid}", "todo", f"Function check {name} at home before the trip",
                            source_key="newgun.check", reason=f"{lifetime} lifetime rounds: treat it as a new gun"))
            out.append(_sug(f"newgun.zero.{fid}", "todo", f"Zero the sights or optic on {name}",
                            source_key="newgun.zero", reason="First trips with a new gun"))
            goals.append(f"Put malfunction-free rounds through {name} before trusting it (count so far: {lifetime})")
            out.append(_sug(f"newgun.breakin.{fid}", "todo", f"Break-in cleaning for {name} after the trip",
                            source_key="newgun.breakin", reason="First trips with a new gun"))

        if on.get("maintenance", True):
            interval = gun.get("cleaning_interval")
            since = int(stats.get("rounds_since_cleaning") or 0)
            due = bool(gun.get("cleaning_due"))
            close = bool(interval) and since >= CLEANING_SOON * interval
            if due or close:
                state = "overdue" if due else "coming up"
                out.append(_sug(f"clean.{fid}", "todo", f"Clean and inspect {name} before or after the trip",
                                detail=f"{since} rounds since cleaning" + (f" (interval {interval})" if interval else ""),
                                reason=f"Cleaning {state}"))

        if on.get("malfunctions", True):
            since_day = date.fromordinal(date.fromisoformat(today).toordinal() - RECENT_DAYS).isoformat()
            malf = conn.execute(
                """
                SELECT COUNT(*) FROM malfunctions m JOIN range_days rd ON rd.id = m.range_day_id
                WHERE m.firearm_id = ? AND rd.shot_date >= ?
                """,
                (fid, since_day),
            ).fetchone()[0]
            if malf:
                out.append(_sug(f"malf.{fid}", "todo", f"Diagnose {name}: try other mags and ammo",
                                detail=f"{malf} malfunction{'s' if malf != 1 else ''} in the last {RECENT_DAYS} days. Note the mag and ammo each time.",
                                reason="Recent malfunctions"))

        caliber = (gun.get("caliber") or "").strip()
        if caliber and caliber.lower() not in low_seen:
            lines = [line for line in ammo_lines if (line["caliber"] or "").strip().lower() == caliber.lower()]
            if lines and all(line["low_stock"] for line in lines):
                low_seen.add(caliber.lower())
                have = sum(line["on_hand"] for line in lines)
                need = max(0, BRING_ROUNDS - have)
                out.append(_sug(f"ammo.{caliber.lower()}", "check", f"Restock / bring {need if need else BRING_ROUNDS} rounds of {caliber}",
                                reason=f"Ammo tracking shows {have} rounds of {caliber} on hand (low stock)"))

    # --- always: goals and one standard drill ---
    if not goals:
        goals.append("Accuracy before speed: slow, careful groups to warm up")
    goals.append("Review targets between short sets and note one thing to fix")
    out.append(_sug("goals", "goals", "Goals: " + "; ".join(goals[:2]), value="\n".join(goals[:2]),
                    reason="Added to the end of your goals" if str(data.get("goals") or "").strip() else "Fills in your goals"))

    drill = range_guide.find_item(_drill_for(conn, plan_id))
    out.append(_sug(f"drill.{drill['id']}", "todo", f"Drill: {drill['title']}", detail=f"Log: {drill['log']}" if drill["log"] else "",
                    todo_kind="drill", source_key=drill["id"], reason="One standard drill to track progress (rotates each plan)"))
    return {"suggestions": out}
