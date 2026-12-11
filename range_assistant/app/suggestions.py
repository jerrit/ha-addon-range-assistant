"""Bundled suggestion lists plus values already saved in the database.

Nothing here is fetched from the network. Caliber and the other free-text
fields stay free text; these lists only fill chips in the form.
"""

from __future__ import annotations

import sqlite3

from app.errors import BadInput

CALIBERS = [
    "9mm",
    ".45 ACP",
    ".40 S&W",
    ".380 ACP",
    "10mm Auto",
    ".38 Special",
    ".357 Magnum",
    ".357 SIG",
    ".22 LR",
    ".22 WMR",
    ".17 HMR",
    ".223 Remington",
    "5.56 NATO",
    ".300 AAC Blackout",
    ".308 Winchester",
    "7.62x51 NATO",
    "7.62x39",
    "5.45x39",
    ".30-06 Springfield",
    ".30-30 Winchester",
    ".300 Winchester Magnum",
    ".270 Winchester",
    ".243 Winchester",
    "6.5 Creedmoor",
    "6.5 Grendel",
    "6mm ARC",
    "7mm Remington Magnum",
    ".45-70 Government",
    "12 gauge",
    "20 gauge",
    "28 gauge",
    ".410 bore",
    ".44 Magnum",
    ".44 Special",
    ".45 Colt",
    ".32 ACP",
    ".25 ACP",
    ".327 Federal Magnum",
    "9mm Makarov",
    ".50 BMG",
]

MAKES = [
    "Glock",
    "Smith & Wesson",
    "Sig Sauer",
    "Springfield Armory",
    "Ruger",
    "Colt",
    "Beretta",
    "CZ",
    "Walther",
    "Heckler & Koch",
    "Daniel Defense",
    "Bravo Company",
    "Aero Precision",
    "Palmetto State Armory",
    "Mossberg",
    "Remington",
    "Winchester",
    "Browning",
    "FN",
    "Kimber",
    "Taurus",
    "Canik",
    "Shadow Systems",
    "Staccato",
    "Wilson Combat",
    "Savage",
    "Tikka",
    "Bergara",
    "Henry",
    "Marlin",
    "Benelli",
    "KelTec",
    "IWI",
    "Zastava",
    "Chiappa",
    "Barrett",
]

FIREARM_TYPES = ["Pistol", "Revolver", "Rifle", "Shotgun", "PCC", "SBR", "SBS", "Other"]

WEATHER = ["Clear", "Cloudy", "Rain", "Windy", "Hot", "Cold", "Humid", "Indoor"]

SERIAL_LABELS = [
    "Frame",
    "Receiver",
    "Slide",
    "Barrel",
    "Cylinder",
    "Bolt",
    "Upper",
    "Lower",
    "Suppressor",
]

LICENSE_TYPES = [
    "LTC",
    "CHL",
    "CCW",
    "C&R",
    "FFL",
    "NFA tax stamp",
    "Form 4",
    "Form 1",
    "Other",
]

FIELDS = {
    "caliber",
    "make",
    "type",
    "weather",
    "range_location",
    "serial_label",
    "license_type",
    "ammo_brand",
    "ammo_load",
}

AMMO_BRANDS = [
    "Federal",
    "Winchester",
    "Remington",
    "Hornady",
    "CCI",
    "Speer",
    "Blazer",
    "PMC",
    "Fiocchi",
    "Sellier & Bellot",
    "Magtech",
    "Aguila",
    "Norma",
    "Underwood",
    "Wolf",
    "Tula",
]

AMMO_LOADS = [
    "115gr FMJ",
    "124gr FMJ",
    "147gr FMJ",
    "124gr JHP",
    "230gr FMJ",
    "40gr LRN",
    "55gr FMJ",
    "62gr green tip",
    "77gr OTM",
    "123gr FMJ",
    "168gr BTHP",
    "00 Buck",
    "#8 shot",
    "1 oz slug",
]


def _merge(seed: list[str], extra: list[str]) -> list[str]:
    seen = {item.casefold() for item in seed}
    out = list(seed)
    for item in sorted(extra, key=str.casefold):
        if item and item.casefold() not in seen:
            out.append(item)
            seen.add(item.casefold())
    return out


def _distinct(conn: sqlite3.Connection, sql: str) -> list[str]:
    return [row[0] for row in conn.execute(sql) if row[0]]


def suggestions(conn: sqlite3.Connection, field: str) -> list[str]:
    if field not in FIELDS:
        raise BadInput("Unknown suggestion field")
    if field == "caliber":
        return _merge(CALIBERS, _distinct(conn, "SELECT DISTINCT caliber FROM firearms"))
    if field == "make":
        return _merge(MAKES, _distinct(conn, "SELECT DISTINCT make FROM firearms"))
    if field == "type":
        return _merge(FIREARM_TYPES, _distinct(conn, "SELECT DISTINCT firearm_type FROM firearms"))
    if field == "weather":
        return _merge(WEATHER, _distinct(conn, "SELECT DISTINCT weather FROM range_days"))
    if field == "range_location":
        return _distinct(
            conn,
            "SELECT DISTINCT location FROM range_days WHERE location != '' ORDER BY location COLLATE NOCASE",
        )
    if field == "serial_label":
        return _merge(SERIAL_LABELS, _distinct(conn, "SELECT DISTINCT label FROM firearm_serials"))
    if field == "ammo_brand":
        return _merge(AMMO_BRANDS, _distinct(conn, "SELECT DISTINCT brand FROM ammo"))
    if field == "ammo_load":
        return _merge(AMMO_LOADS, _distinct(conn, "SELECT DISTINCT load FROM ammo"))
    return list(LICENSE_TYPES)
