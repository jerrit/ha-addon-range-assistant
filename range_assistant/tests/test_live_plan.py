"""Linked plan visible in live Range Mode: the session carries its plan, ticks sync, and the feature switch hides it."""

from tests.test_loaners import _gun
from tests.test_range_guide import _plan


def _live(http, plan_id, gun_id):
    response = http.post("/api/sessions", json={"plan_id": plan_id, "guns": [gun_id]})
    assert response.status_code == 201, response.text
    return response.json()


def test_active_session_carries_the_linked_plan(client):
    http, _ = client
    gun = _gun(http)
    plan = _plan(http, firearm_ids=[gun["id"]])
    http.post(f"/api/range-plans/{plan['id']}/todos", json={"source_key": "drill.bill"})
    session = _live(http, plan["id"], gun["id"])
    active = http.get("/api/sessions/active").json()["session"]
    assert active["plan_id"] == plan["id"]
    assert active["plan"]["goals"] == "Group test"
    assert [t["title"] for t in active["plan"]["todos"]] == ["Bill Drill"]
    assert any(c["label"] == "Rag" for c in active["plan"]["checks"])
    assert session["plan"]["id"] == plan["id"]

    http.delete(f"/api/sessions/{session['id']}")
    assert http.post("/api/sessions", json={"guns": [gun["id"]]}).json()["plan"] is None


def test_ticks_sync_with_the_plan_and_are_idempotent(client):
    http, _ = client
    gun = _gun(http)
    plan = _plan(http, firearm_ids=[gun["id"]])
    todo = http.post(f"/api/range-plans/{plan['id']}/todos", json={"title": "Slow fire"}).json()
    session = _live(http, plan["id"], gun["id"])
    sid = session["id"]
    rag = next(c for c in plan["checks"] if c["label"] == "Rag")

    for _ in range(2):  # a retry after a lost reply sends the same tick again
        reply = http.patch(f"/api/sessions/{sid}/plan/checks/{rag['id']}", json={"checked": True})
        assert reply.status_code == 200, reply.text
    assert next(c for c in http.get(f"/api/range-plans/{plan['id']}").json()["checks"] if c["id"] == rag["id"])["checked"] is True
    assert next(c for c in reply.json()["plan"]["checks"] if c["id"] == rag["id"])["checked"] is True

    http.patch(f"/api/sessions/{sid}/plan/todos/{todo['id']}", json={"done": True})
    assert http.get(f"/api/range-plans/{plan['id']}").json()["todos"][0]["done"] is True
    # the plan page sees the same state, and a change there shows in the session
    http.patch(f"/api/range-plans/{plan['id']}/checks/{rag['id']}", json={"checked": False})
    assert next(c for c in http.get("/api/sessions/active").json()["session"]["plan"]["checks"] if c["id"] == rag["id"])["checked"] is False

    assert http.patch(f"/api/sessions/{sid}/plan/checks/{rag['id']}", json={"checked": "yes"}).status_code == 400
    assert http.patch(f"/api/sessions/{sid}/plan/checks/99999", json={"checked": True}).status_code == 404


def test_tick_refused_when_session_has_no_plan_or_feature_is_off(client):
    http, _ = client
    gun = _gun(http)
    plan = _plan(http, firearm_ids=[gun["id"]])
    session = http.post("/api/sessions", json={"guns": [gun["id"]]}).json()
    rag = plan["checks"][0]
    assert http.patch(f"/api/sessions/{session['id']}/plan/checks/{rag['id']}", json={"checked": True}).status_code == 400
    http.delete(f"/api/sessions/{session['id']}")

    session = _live(http, plan["id"], gun["id"])
    http.patch("/api/features", json={"range_guide": False})
    assert http.get("/api/sessions/active").json()["session"]["plan"] is None
    assert http.patch(f"/api/sessions/{session['id']}/plan/checks/{rag['id']}", json={"checked": True}).status_code == 404


def test_live_panel_markup_sits_below_the_gun_tiles():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    page = js[js.index("async function renderSession(alive)"):]
    assert page.index('id="session-guns"') < page.index('data-action="session-add-gun"') < page.index('id="session-plan"') < page.index("session-bar")
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert html.index("js/planqueue.js") < html.index("js/app.js")
