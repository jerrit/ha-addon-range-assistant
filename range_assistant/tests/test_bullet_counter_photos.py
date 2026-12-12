"""1.11.3: the range day form reuses the brass cartridge counter, and range days show gun photos."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")


def _fn(name: str, end: str) -> str:
    start = JS.index(f"function {name}(")
    return JS[start:JS.index(end, start)]


def test_form_and_past_day_share_one_bullet_stepper():
    helper = _fn("bulletStepper", "\n}\n")
    assert 'class="bs-btn" data-step="-1"' in helper and 'class="bs-btn" data-step="1"' in helper
    assert helper.index('data-step="-1"') < helper.index("data-rounds=") < helper.index('data-step="1"')
    assert "roundSvg(1)" in helper
    form = _fn("paintFormGuns", "\n}\n")
    assert "bulletStepper(gun, index)" in form
    assert 'class="stepper"' not in form
    detail = _fn("paintDetailGuns", "async function renderRangeForm(")
    assert "bulletStepper(gun, index)" in detail
    assert JS.count('class="bs-btn"') == 2  # markup lives only in the shared helper


def test_stepper_handlers_keep_the_zero_floor():
    assert "Math.max(0, (parseInt(input.value, 10) || 0) + delta)" in JS
    assert "Math.max(0, parseInt(input.value, 10) || 0)" in JS


def test_gun_photo_next_to_name_with_placeholder():
    thumb = _fn("gunThumb", "\n}\n")
    assert '"/thumb"' in thumb and "cover_photo_id" in thumb
    assert "gunPlaceholder(gun" in thumb
    for name, end in (("paintFormGuns", "\n}\n"), ("paintDetailGuns", "async function renderRangeForm(")):
        body = _fn(name, end)
        assert '<div class="gun-head">${gunThumb(gun)}' in body, name
    assert ".gun-thumb" in CSS


def test_range_day_api_returns_cover_photo(client):
    import io

    from PIL import Image

    from tests.test_loaners import _gun, _loaner, _shoot

    http, _ = client
    with_photo = _gun(http)
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (90, 90, 90)).save(buf, "PNG")
    up = http.post(
        f"/api/firearms/{with_photo['id']}/photos",
        files={"file": ("gun.png", buf.getvalue(), "image/png")},
        data={"kind": "gallery"},
    )
    assert up.status_code == 201, up.text
    loaner = _loaner(http)
    day = _shoot(http, [with_photo["id"], loaner["id"]])
    guns = {g["firearm_id"]: g for g in http.get(f"/api/range-days/{day['id']}").json()["guns"]}
    assert guns[with_photo["id"]]["cover_photo_id"] == up.json()["id"]
    assert guns[loaner["id"]]["cover_photo_id"] is None
    assert "firearm_type" in guns[loaner["id"]]
