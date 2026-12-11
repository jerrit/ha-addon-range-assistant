import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_firearms_tab_is_a_pistol_outline():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    tab = re.search(r'data-tab="firearms".*?</button>', html, re.S).group(0)
    assert 'stroke-width="1.8"' in tab  # same weight as Home, Range, More
    assert "M7 14V9h3" not in tab  # the old squiggle
    assert tab.count("<path") >= 3  # body, trigger, serrations/ejection port


def test_firearm_placeholder_replaces_initials():
    js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "function gunPlaceholder(" in js
    assert '(gun.make || "RA").slice(0, 1)' not in js
    assert '(item.title || "F").slice(0, 1)' not in js
    assert js.count("gunPlaceholder(") >= 5  # definition + list, attention, gun page, picker
    for kind in ("pistol", "revolver", "rifle", "shotgun"):
        assert f"{kind}: `<path" in js
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    assert ".gun-ph {" in css


def test_attention_items_carry_firearm_type(client):
    http, _ = client
    http.post("/api/firearms", json={"make": "Ruger", "model": "GP100", "firearm_type": "Revolver"})
    rows = [r for r in http.get("/api/dashboard").json()["needs_attention"] if r["type"] == "firearm"]
    assert rows and rows[0]["firearm_type"] == "Revolver"
