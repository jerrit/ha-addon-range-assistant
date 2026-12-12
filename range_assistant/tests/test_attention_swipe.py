"""Swipe on a gun in Needs attention: clear it until something new comes up, or snooze it for 30 days."""

from datetime import date, timedelta

from app import attention
from app.db import connect


def _gun(http, **extra):
    payload = {"make": "Ruger", "model": "10/22", "caliber": ".22 LR", "serial": "", "cleaning_interval": 100}
    payload.update(extra)
    return http.post("/api/firearms", json=payload).json()


def _home(http):
    return http.get("/api/dashboard").json()


def _gun_ids(home):
    return {item["id"] for item in home["needs_attention"] if item["type"] == "firearm"}


def test_clear_hides_until_a_new_reason_appears(client):
    http, _ = client
    gun = _gun(http)
    assert gun["id"] in _gun_ids(_home(http))
    response = http.post(f"/api/attention/firearms/{gun['id']}", json={"action": "clear"})
    assert response.status_code == 200, response.text
    home = _home(http)
    assert gun["id"] not in _gun_ids(home)
    assert home["attention_hidden"] == 1
    # Something new: cleaning comes due, so the gun is back.
    http.post("/api/range-days", json={"shot_date": "2026-12-01", "guns": [{"firearm_id": gun["id"], "rounds": 150}]})
    home = _home(http)
    assert gun["id"] in _gun_ids(home)
    assert home["attention_hidden"] == 0


def test_resolved_reason_coming_back_shows_again(client, tmp_path):
    http, data = client
    gun = _gun(http, serial="SN-1")
    http.post("/api/range-days", json={"shot_date": "2026-12-01", "guns": [{"firearm_id": gun["id"], "rounds": 150}]})
    http.post(f"/api/attention/firearms/{gun['id']}", json={"action": "clear"})
    assert gun["id"] not in _gun_ids(_home(http))
    # The remembered reasons shrink as things get fixed; once they're all gone the clear is dropped.
    conn = connect(data / "range_assistant.db")
    try:
        items = [{"type": "firearm", "id": gun["id"], "urgent": [], "missing": ["No photo"]}]
        visible, hidden = attention.apply(conn, items, date.today())
        assert hidden == 1 and not visible
        row = conn.execute("SELECT reasons FROM attention_dismissals WHERE firearm_id = ?", (gun["id"],)).fetchone()
        assert "Cleaning due" not in row["reasons"]
        items[0]["urgent"] = ["Cleaning due"]  # due again later
        visible, hidden = attention.apply(conn, items, date.today())
        assert visible and hidden == 0
    finally:
        conn.close()


def test_snooze_hides_for_30_days_whatever_comes_up(client):
    http, data = client
    gun = _gun(http)
    result = http.post(f"/api/attention/firearms/{gun['id']}", json={"action": "snooze"}).json()
    assert (date.fromisoformat(result["until"]) - date.today()).days in (29, 30, 31)  # local vs UTC day
    http.post("/api/range-days", json={"shot_date": "2026-12-01", "guns": [{"firearm_id": gun["id"], "rounds": 150}]})
    assert gun["id"] not in _gun_ids(_home(http))
    conn = connect(data / "range_assistant.db")
    try:
        items = [{"type": "firearm", "id": gun["id"], "urgent": ["Cleaning due"], "missing": []}]
        later = date.fromisoformat(result["until"])
        assert attention.apply(conn, items, later - timedelta(days=1))[1] == 1
        visible, hidden = attention.apply(conn, items, later)
        assert visible and hidden == 0
        assert conn.execute("SELECT COUNT(*) FROM attention_dismissals").fetchone()[0] == 0
    finally:
        conn.close()


def test_undo_and_show_again(client):
    http, _ = client
    one, two = _gun(http, model="A"), _gun(http, model="B")
    http.post(f"/api/attention/firearms/{one['id']}", json={"action": "clear"})
    http.post(f"/api/attention/firearms/{two['id']}", json={"action": "snooze"})
    assert _home(http)["attention_hidden"] == 2
    assert http.delete(f"/api/attention/firearms/{one['id']}").status_code == 204
    assert one["id"] in _gun_ids(_home(http))
    assert http.delete("/api/attention").json() == {"restored": 1}
    assert two["id"] in _gun_ids(_home(http))


def test_bad_requests(client):
    http, _ = client
    gun = _gun(http)
    assert http.post(f"/api/attention/firearms/{gun['id']}", json={"action": "later"}).status_code == 400
    assert http.post("/api/attention/firearms/9999", json={"action": "clear"}).status_code == 404


def test_dismissals_survive_a_backup_restore(client):
    http, _ = client
    gun = _gun(http)
    http.post(f"/api/attention/firearms/{gun['id']}", json={"action": "clear"})
    zipped = http.get("/api/export").content
    http.delete("/api/attention")
    restored = http.post("/api/import", files={"file": ("backup.zip", zipped, "application/zip")})
    assert restored.status_code == 200, restored.text
    assert gun["id"] not in _gun_ids(_home(http))
