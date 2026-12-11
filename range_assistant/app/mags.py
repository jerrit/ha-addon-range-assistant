"""Magazine silhouettes: resolve a magazine's drawing style.

'auto' infers from the gun's type, make/model, and the gun's standard
capacity (a known factory capacity, else the smallest mag on file).
Anything above standard is drawn as extended: +1..+3 gets an extension
baseplate on a standard-length body; more gets a longer body.
"""

from __future__ import annotations

import re

MAG_STYLES = (
    "auto", "double_stack", "single_stack", "extended", "rifle_ar",
    "rifle_straight", "drum", "shotgun", "revolver",
)
MAG_BASEPLATES = ("auto", "flush", "pinky", "plus")

# (make pattern, model pattern, standard capacity, slim)
KNOWN = [
    ("glock", r"\b43x\b|\b48\b", 10, True),
    ("glock", r"\b(42|43)\b", 6, True),
    ("glock", r"\b19x\b", 17, False),
    ("glock", r"\b(17|34|45|47)\b", 17, False),
    ("glock", r"\b(19|22)\b", 15, False),
    ("glock", r"\b(26|29|30|27|33)\b", 10, False),
    ("glock", r"\b(23|32)\b", 13, False),
    ("glock", r"\b(20|21|41)\b", 13, False),
    ("smith|s&w", r"shield\s*plus", 10, True),
    ("smith|s&w", r"shield\s*ez", 8, True),
    ("smith|s&w", r"shield", 7, True),
    ("smith|s&w", r"equalizer", 13, False),
    ("smith|s&w", r"compact", 15, False),
    ("smith|s&w", r"m&p", 17, False),
    ("sig", r"p365\s*xl|p365x", 12, True),
    ("sig", r"p365", 10, True),
    ("sig", r"p938", 6, True),
    ("sig", r"p320|p226|m17|m18", 17, False),
    ("sig", r"p229", 15, False),
    ("springfield", r"hellcat", 11, True),
    ("ruger", r"lcp", 6, True),
    ("ruger", r"lc9|ec9", 7, True),
    ("ruger", r"10/22", 10, False),
    ("", r"1911", 8, True),
    ("beretta", r"92|m9", 15, False),
    ("cz", r"p-?10\s*c", 15, False),
    ("cz", r"75|shadow", 16, False),
]


def gun_profile(gun: dict, mags: list[dict]) -> dict:
    make = (gun.get("make") or "").lower()
    model = (gun.get("model") or "").lower()
    kind = (gun.get("firearm_type") or "").lower()
    standard, slim = None, False
    for make_re, model_re, cap, is_slim in KNOWN:
        if (not make_re or re.search(make_re, make)) and re.search(model_re, model):
            standard, slim = cap, is_slim
            break
    if standard is None:
        caps = [m["capacity"] for m in mags if m.get("capacity")]
        standard = min(caps) if caps else None
    if "rifle" in kind or "carbine" in kind:
        family = "rifle"
    elif "shotgun" in kind:
        family = "shotgun"
    elif "revolver" in kind:
        family = "revolver"
    else:
        family = "pistol"
    return {
        "family": family,
        "glock": "glock" in make,
        "standard_capacity": standard,
        "slim": slim,
        "caliber": gun.get("caliber") or "",
    }


def resolve(profile: dict, capacity: int, style: str = "auto", baseplate: str = "auto") -> dict:
    cap = max(1, int(capacity or 1))
    standard = profile.get("standard_capacity")
    over = cap - standard if standard and cap > standard else 0
    if style == "auto":
        fam = profile["family"]
        if fam == "shotgun":
            style = "shotgun"
        elif fam == "revolver":
            style = "revolver"
        elif cap >= 50:
            style = "drum"
        elif fam == "rifle":
            rimfire = ".22" in profile.get("caliber", "") or "22 lr" in profile.get("caliber", "").lower()
            style = "rifle_straight" if rimfire or cap <= 10 else "rifle_ar"
        elif over:
            style = "extended"
        elif profile.get("slim") or (standard is None and cap <= 8):
            style = "single_stack"
        else:
            style = "double_stack"
    extended = style == "extended" or (over > 0 and style in ("double_stack", "single_stack"))
    if baseplate == "auto":
        baseplate = "plus" if extended and 0 < over <= 3 else "flush"
    if style == "extended" and not over and standard is None:
        over = 2
    body_rounds = cap - over if baseplate == "plus" and over else cap
    return {
        "style": style,
        "slim": bool(profile.get("slim")) or style == "single_stack",
        "glock": bool(profile.get("glock")),
        "extended": extended,
        "extra": over,
        "baseplate": baseplate,
        "body_rounds": body_rounds,
        "capacity": cap,
    }
