import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_firearms_tab_is_a_pistol_outline():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    tab = re.search(r'data-tab="firearms".*?</button>', html, re.DOTALL).group(0)
    assert "M7 14V9h3" not in tab  # the old squiggle
    assert "M2.4 5.2h18.8" not in tab  # the 1.5.2 blocky outline
    assert 'fill="currentColor"' in tab and 'fill-rule="evenodd"' in tab  # 1.5.3 filled striker pistol with cut-out trigger guard


def test_firearm_placeholder_replaces_initials():
    js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "function gunPlaceholder(" in js
    assert '(gun.make || "RA").slice(0, 1)' not in js
    assert '(item.title || "F").slice(0, 1)' not in js
    assert js.count("gunPlaceholder(") >= 5  # definition + list, attention, gun page, picker
    for kind in ("pistol", "revolver", "rifle", "shotgun"):
        assert re.search(rf"{kind}: `<(path|g) ", js)
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    assert ".gun-ph {" in css


def test_attention_items_carry_firearm_type(client):
    http, _ = client
    http.post("/api/firearms", json={"make": "Ruger", "model": "GP100", "firearm_type": "Revolver"})
    rows = [r for r in http.get("/api/dashboard").json()["needs_attention"] if r["type"] == "firearm"]
    assert rows and rows[0]["firearm_type"] == "Revolver"


def test_placeholder_pistol_matches_nav_icon():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    tab = re.search(r'data-tab="firearms".*?</button>', html, re.DOTALL).group(0)
    body = re.search(r'fill-rule="evenodd" d="([^"]+)"', tab).group(1)
    assert body in js


def test_top_safe_area_dropped_when_embedded():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    assert "window.self !== window.top" in html and 'classList.add("embedded")' in html
    assert "html.embedded .topbar { min-height: 56px; padding-top: 0; }" in css
    # bottom inset for the nav is kept
    assert "padding-bottom: env(safe-area-inset-bottom);" in css
    assert "html.embedded .tabbar" not in css
