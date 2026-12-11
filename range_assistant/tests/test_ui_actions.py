import re
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js"

# Names deliberately re-bound by separate pages (only one page is live at a time).
PER_PAGE = {"discard-draft", "submit"}


def test_no_action_is_bound_twice():
    """Two handlers with one name on the same page silently replace each other (1.4.0 'Add a serial' bug)."""
    names = re.findall(r'actions\["([a-z-]+)"\]\s*=', JS.read_text(encoding="utf-8"))
    dupes = sorted({n for n in names if names.count(n) > 1} - PER_PAGE)
    assert dupes == []


def test_serial_and_wear_part_buttons_are_distinct():
    text = JS.read_text(encoding="utf-8")
    assert 'data-action="add-part">Add a serial' in text
    assert 'data-action="add-maint-part">Add part' in text
