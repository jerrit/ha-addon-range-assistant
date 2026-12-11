"""Built-in cleaning guide suggestions, matched on make + model.

Every URL here was opened and checked (manual PDFs fetched, YouTube videos
confirmed through the oEmbed endpoint) on 2026-12-11. They are only offered as
one-tap suggestions on a matching gun page; nothing is written to a database
until the owner adds one.

Each entry's "pattern" is a regex run against the lower-cased, punctuation-free
"make model" text. If a link goes stale, the owner can edit or delete the saved copy.
"""

from __future__ import annotations

_YT = "https://www.youtube.com/watch?v="
_RUGER = "https://ruger.com/dataProcess/manual/fetch.php/dl/"

SUGGESTIONS: list[dict] = [
    {
        "name": "Derya TM22",
        "pattern": r"\btm22\b",
        "links": [
            {"title": "Derya TM22 owner's manual (PDF)", "url": "https://derya.us/content/manuals/firearms/TM22_Manual.pdf", "kind": "manual"},
            {"title": "Field strip: Derya TM22 semi-auto (Texas Gun Vault)", "url": _YT + "VfPv5rlGNCY", "kind": "video"},
            {"title": "Derya TM22 disassembly and cleaning (TheDyceman)", "url": _YT + "P_Hmr8Odt1Y", "kind": "video"},
        ],
    },
    {
        "name": "Mossberg Maverick 88",
        "pattern": r"\bmaverick\b.*\b88\b|\b88\b.*\bmaverick\b",
        "links": [
            {
                "title": "Maverick 88 / 91 owner's manual (PDF)",
                "url": "https://s3.amazonaws.com/files.ammunitiondepot.com/mossberg-firearms/shotguns/mossberg-maverick-88-and-91-shotgun-manual.pdf",
                "kind": "manual",
            },
            {"title": "Maverick 88 field strip and reassembly (GunsGearN Freedom)", "url": _YT + "xvuhZwXhRk4", "kind": "video"},
            {"title": "Maverick 88 disassembly (The Hunting Gear Guy)", "url": _YT + "jWepepiiZI8", "kind": "video"},
        ],
    },
    {
        "name": "Ruger LCP II",
        "pattern": r"\blcp ?(ii|2)\b",
        "links": [
            {"title": "Ruger LCP II instruction manual (PDF)", "url": _RUGER + "44/manual.pdf", "kind": "manual"},
            {"title": "Ruger LCP II disassembly, cleaning and reassembly (Ruger tech tip)", "url": _YT + "arMiop5PJKE", "kind": "video"},
            {"title": "Ruger LCP II field strip (Gear Know-How)", "url": _YT + "PxSTXhBq54o", "kind": "video"},
        ],
    },
    {
        "name": "Ruger LCP (original)",
        "pattern": r"\blcp\b(?! ?(ii|2|max|custom)\b)",
        "links": [
            {"title": "Ruger LCP instruction manual (PDF)", "url": _RUGER + "43/manual.pdf", "kind": "manual"},
            {"title": "Ruger LCP disassembly (Brownells)", "url": _YT + "2VIhgbvNQHA", "kind": "video"},
            {"title": "Cleaning the Ruger LCP (Talon Holsters)", "url": _YT + "d1pcLtfAQA4", "kind": "video"},
        ],
    },
    {
        "name": "S&W M&P Shield Plus",
        "pattern": r"\bshield plus\b",
        "links": [
            {
                "title": "M&P Shield Plus safety and instruction manual (PDF)",
                "url": "https://assets.contentstack.io/v3/assets/bltb61dcb3c40854cd9/blta749f7a212469cbc/636be9ea7487894eca7dc754/S%26W_SHIELD_PLUS_Manual_022822_3015224.pdf",
                "kind": "manual",
            },
            {"title": "Shield / Shield Plus cleaning and maintenance (Smith & Wesson)", "url": _YT + "XY65B-hGL8A", "kind": "video"},
            {"title": "M&P 9 Shield Plus field strip (Guncademy)", "url": _YT + "J-NQLnuiC58", "kind": "video"},
        ],
    },
    {
        "name": "Tisas 1911 A1",
        "pattern": r"(?=.*\b(tisas|sds)\b)(?=.*\b1911\b)",
        "links": [
            {
                "title": "Tisas pistols user manual, 1911 A1 included (PDF)",
                "url": "https://s3.amazonaws.com/files.ammunitiondepot.com/tisas-firearms/tisas-m1911-owners-manual.pdf",
                "kind": "manual",
            },
            {"title": "SDS Imports Tisas Government 1911A1 teardown (J. Beau)", "url": _YT + "CWgGdc9NDPs", "kind": "video"},
            {"title": "1911 field strip (TFB TV)", "url": _YT + "YVovu46Olpw", "kind": "video"},
        ],
    },
]
