"""Suggest button on the plan form: each rule of the local suggestion engine, feature switches, and no duplicates when applied."""

from tests.test_loaners import _gun, _loaner


def _suggest(http, **payload):
    response = http.post("/api/range-plans/suggest", json=payload)
    assert response.status_code == 200, response.text
    return response.json()["suggestions"]


def _ids(items):
    return [item["id"] for item in items]


def _day(http, gun_ids, rounds=50, when="2026-12-01", location="North Range", malf=None):
    guns = [{"firearm_id": g, "rounds": rounds} for g in gun_ids]
    day = http.post("/api/range-days", json={"shot_date": when, "location": location, "guns": guns})
    assert day.status_code in (200, 201), day.text
    return day.json()


def test_always_offers_goals_and_a_drill_and_fills_the_range_from_the_last_range_day(client):
    http, _ = client
    gun = _gun(http)
    _day(http, [gun["id"]], location="North Range")
    items = _suggest(http, firearm_ids=[gun["id"]])
    ids = _ids(items)
    assert "goals" in ids and any(i.startswith("drill.") for i in ids)
    field = next(i for i in items if i["id"] == "field.location")
    assert field["value"] == "North Range"
    assert not any(i["id"] == "field.location" for i in _suggest(http, firearm_ids=[gun["id"]], location="Indoor"))


def test_drill_rotates_between_plans(client):
    http, _ = client
    first = next(i for i in _suggest(http) if i["id"].startswith("drill."))["source_key"]
    plan = http.post("/api/range-plans", json={"plan_date": "2026-12-20"}).json()
    http.post(f"/api/range-plans/{plan['id']}/todos", json={"source_key": first})
    second = next(i for i in _suggest(http) if i["id"].startswith("drill."))["source_key"]
    assert second != first and second.startswith("drill.")


def test_no_guns_chosen_suggests_guns_not_shot_in_a_while(client):
    http, _ = client
    fresh = _gun(http, model="New", serial="S-1", prior_rounds=1000)
    stale = _gun(http, model="Old", serial="S-2", prior_rounds=1000)
    _day(http, [fresh["id"]], when="2026-12-10")
    _day(http, [stale["id"]], when="2026-06-01")
    guns = [i for i in _suggest(http, firearm_ids=[]) if i["kind"] == "gun"]
    assert stale["id"] in [g["firearm_id"] for g in guns]
    assert next(g["firearm_id"] for g in guns) == stale["id"]  # the stale gun ranks first


def test_new_gun_gets_first_trip_steps(client):
    http, _ = client
    new = _gun(http, prior_rounds=0)
    ids = _ids(_suggest(http, firearm_ids=[new["id"]]))
    assert {f"newgun.check.{new['id']}", f"newgun.zero.{new['id']}", f"newgun.breakin.{new['id']}"} <= set(ids)
    goals = next(i for i in _suggest(http, firearm_ids=[new["id"]]) if i["id"] == "goals")
    assert "malfunction-free" in goals["value"]
    used = _gun(http, model="Used", serial="S-9", prior_rounds=5000)
    assert not any(i.startswith("newgun.") for i in _ids(_suggest(http, firearm_ids=[used["id"]])))


def test_cleaning_due_only_when_maintenance_is_on(client):
    http, _ = client
    gun = _gun(http, prior_rounds=5000, prior_since_cleaning=900, cleaning_interval=500)
    assert f"clean.{gun['id']}" in _ids(_suggest(http, firearm_ids=[gun["id"]]))
    http.patch("/api/features", json={"maintenance": False})
    assert f"clean.{gun['id']}" not in _ids(_suggest(http, firearm_ids=[gun["id"]]))


def test_loaner_gets_buddy_tips(client):
    http, _ = client
    loaner = _loaner(http)
    items = _suggest(http, firearm_ids=[loaner["id"]])
    assert f"loaner.{loaner['id']}" in _ids(items)
    assert not any(i.startswith("newgun.") for i in _ids(items))


def test_recent_malfunctions_suggest_diagnosing(client):
    http, _ = client
    gun = _gun(http, prior_rounds=5000)
    session = http.post("/api/sessions", json={"guns": [gun["id"]]}).json()
    http.post(f"/api/sessions/{session['id']}/taps", json={"firearm_id": gun["id"], "delta": 20})
    http.post(f"/api/sessions/{session['id']}/taps", json={"firearm_id": gun["id"], "kind": "malfunction", "type": "ftf"})
    http.post(f"/api/sessions/{session['id']}/end", json={})
    assert f"malf.{gun['id']}" in _ids(_suggest(http, firearm_ids=[gun["id"]]))
    http.patch("/api/features", json={"malfunctions": False})
    assert f"malf.{gun['id']}" not in _ids(_suggest(http, firearm_ids=[gun["id"]]))


def test_low_ammo_suggests_restock_only_when_ammo_tracking_is_on(client):
    http, _ = client
    gun = _gun(http, prior_rounds=5000)
    line = http.post("/api/ammo", json={"caliber": "9mm", "brand": "Federal", "low_stock_threshold": 100}).json()
    http.post(f"/api/ammo/{line['id']}/adjust", json={"delta": 20})
    checks = [i for i in _suggest(http, firearm_ids=[gun["id"]]) if i["kind"] == "check"]
    assert checks and "9mm" in checks[0]["title"] and "80" in checks[0]["title"]
    http.patch("/api/features", json={"ammo": False})
    assert not [i for i in _suggest(http, firearm_ids=[gun["id"]]) if i["kind"] == "check"]


def test_suggest_is_gated_by_the_range_guide_switch_and_writes_nothing(client):
    http, _ = client
    before = http.get("/api/range-plans?when=all").json()
    _suggest(http)
    assert http.get("/api/range-plans?when=all").json() == before
    http.patch("/api/features", json={"range_guide": False})
    assert http.post("/api/range-plans/suggest", json={}).status_code == 404


def test_applying_suggestions_does_not_duplicate_guide_items():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    body = js[js.index('actions["suggest-apply"]'):]
    body = body[:body.index("paintPending();\n      toast")]
    assert 'haveTodos.has("k:" + item.source_key)' in body  # a drill already on the plan is skipped by its guide key
    assert "haveChecks.includes(norm(item.title))" in body
    assert "!form.location.value.trim()" in body  # never overwrites a typed range
    assert 'data-action="plan-suggest"' in js
