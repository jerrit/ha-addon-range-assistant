"""Range page: two mirrored tiles (start a range day with a bullseye, plan your range day)."""

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
JS = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "app.css").read_text(encoding="utf-8")


def _tiles() -> str:
    start = JS.index("function rangeLaunchTiles(")
    return JS[start:JS.index("async function renderRange(alive)", start)]


def test_range_page_uses_the_two_tiles():
    page = JS[JS.index("async function renderRange(alive)"):]
    page = page[:page.index("\n}\n")]
    assert "rangeLaunchTiles(live.session, plans)" in page
    assert "rangeModeButton(" not in page
    home = JS[JS.index("async function renderHome("):]
    assert "rangeModeButton(live.session)" in home[:home.index("\n}\n")]  # Home keeps its button


def test_tiles_start_and_plan_and_hide_plan_when_feature_off():
    body = _tiles()
    assert 'data-href="#/session/start"' in body and 'data-href="#/session"' in body  # start, or back to a running session
    assert 'tile-word">START<' in body and "BULLSEYE_SVG" in body and "class=\"bullseye\"" in JS
    assert "Plan your range day" in body and "PLAN_ICON_SVG" in body
    assert 'if (!feat("range_guide")) return `<div class="range-tiles single">' in body
    assert "grid-template-columns: 1fr 1fr" in CSS and ".range-tiles.single" in CSS
