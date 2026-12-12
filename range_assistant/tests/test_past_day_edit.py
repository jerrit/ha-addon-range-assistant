"""1.11.1: a past range day's round counts are read-only until Edit is pressed."""

from pathlib import Path

JS = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")


def _detail_painter() -> str:
    start = JS.index("function paintDetailGuns() {")
    return JS[start:JS.index("async function renderRangeForm(", start)]


def test_past_day_counts_are_read_only_by_default():
    body = _detail_painter()
    assert "const editing = !!pageData.detailEditing;" in body
    # the inputs and +/- buttons only exist in the editing branch
    assert "${editing ? bulletStepper(gun, index)" in body and "data-rounds=" not in body.split("${editing ? bulletStepper")[0]
    assert "bullet-stepper ro" in body
    assert "pageData.detailEditing = false;" in JS  # every visit starts read-only


def test_edit_mode_has_save_and_cancel_and_nothing_autosaves():
    body = _detail_painter()
    for action in ("rounds-edit", "rounds-save", "rounds-cancel"):
        assert f'data-action="{action}"' in body, action
        assert f'actions["{action}"]' in JS, action
    save = JS[JS.index("function queueRoundSave() {"):]
    save = save[:save.index("\n}\n")]
    assert "send(" not in save  # changing a count no longer saves by itself
    assert 'actions["rounds-save"]' in JS and '"PATCH"' in JS[JS.index('actions["rounds-save"]'):JS.index('actions["rounds-save"]') + 600]


def test_live_range_mode_is_untouched():
    assert 'data-action="mag"' in JS and "Live.tap(" in JS


def test_bullet_stepper_in_edit_mode_and_bullet_in_read_only_view():
    body = _detail_painter()
    assert body.count("bullet-stepper") == 1  # the read-only bullet; edit mode uses the shared helper
    assert "${editing ? bulletStepper(gun, index)" in body
    helper = JS[JS.index("function bulletStepper("):]
    helper = helper[:helper.index("\n}\n")]
    assert 'class="bs-btn" data-step="-1"' in helper and 'class="bs-btn" data-step="1"' in helper
    assert helper.index('data-step="-1"') < helper.index("data-rounds=") < helper.index('data-step="1"')
    assert "roundSvg(1)" in helper and "roundSvg(1)" in body
    assert "rounds-ro" not in body
