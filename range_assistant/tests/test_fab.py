import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def _fab_rule(css: str) -> str:
    rules = re.findall(r"(?:^|\n)\.fab \{([^}]*)\}", css)
    assert rules, "missing .fab rule"
    return "\n".join(rules)


def test_fab_is_a_fixed_circle():
    rule = re.sub(r"/\*.*?\*/", "", _fab_rule((STATIC / "css" / "app.css").read_text(encoding="utf-8")), flags=re.DOTALL)
    decl = dict(re.findall(r"([\w-]+)\s*:\s*([^;]+);", rule))
    width = float(decl["width"].replace("px", ""))
    height = float(decl["height"].replace("px", ""))
    assert width == height >= 56, (width, height)
    assert decl["box-sizing"].strip() == "border-box"
    assert decl["padding"].strip() == "0"
    assert decl["aspect-ratio"].replace(" ", "") in {"1", "1/1"}
    assert decl["flex-shrink"].strip() == "0"
    assert decl["border"].strip() == "0"
    assert decl["justify-self"].strip() == "center"


def test_fab_is_a_cartridge_head_and_keeps_its_label():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    button = re.search(r'<button class="fab"[^>]*>(.*?)</button>', html, re.DOTALL)
    assert button and 'aria-label="Add"' in button.group(0)
    assert 'data-action="open-create"' in button.group(0)
    assert "<svg" in button.group(1) and "fabPrimer" in button.group(1)
    assert ".fab:active" in (STATIC / "css" / "app.css").read_text(encoding="utf-8")
