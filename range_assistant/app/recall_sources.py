"""Curated pages the recall watch reads.

Every URL here was fetched and read on 2026-12-11 (see DOCS.md). Manufacturers
change their sites; a page that stops loading is reported in Settings and the
rest keep working. `makes` lists how the maker's name is written (lowercase
words, "&" dropped). A page with no `makes` is an aggregate that covers many
makers, so a firearm's make must also appear in the matching text.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    makes: tuple[str, ...] = ()
    single: bool = False  # one notice on the page: report at most one hit per firearm, titled by the page


# Maker aliases, shared by the sources and by the matcher. Lowercase, "&" dropped.
MAKER_ALIASES: dict[str, tuple[str, ...]] = {
    "smith_wesson": ("smith wesson", "smith and wesson", "s w", "sw"),
    "ruger": ("ruger", "sturm ruger"),
    "glock": ("glock",),
    "mossberg": ("mossberg", "maverick", "o f mossberg"),
    "sig": ("sig sauer", "sig", "sigsauer"),
    "springfield": ("springfield armory", "springfield"),
    "taurus": ("taurus",),
    "remington": ("remington", "remarms", "rem arms"),
    "savage": ("savage arms", "savage"),
    "henry": ("henry repeating arms", "henry"),
    "tisas": ("tisas", "tisas usa", "sds imports", "sds arms"),
    "derya": ("derya", "derya arms"),
    "kimber": ("kimber",),
    "cz": ("cz", "cz usa"),
    "walther": ("walther",),
    "beretta": ("beretta",),
    "colt": ("colt",),
    "canik": ("canik",),
}

SOURCES: tuple[Source, ...] = (
    Source("smith_wesson", "Smith & Wesson recalls", "https://www.smith-wesson.com/safety/recalls", MAKER_ALIASES["smith_wesson"]),
    Source("ruger", "Ruger safety announcements", "https://ruger.com/safety/announcements.html", MAKER_ALIASES["ruger"]),
    Source("mossberg", "Mossberg recalls", "https://www.mossberg.com/support/recalls", MAKER_ALIASES["mossberg"]),
    Source("mossberg_news", "Mossberg news (recall notices)", "https://resources.mossberg.com/journal/tag/news", MAKER_ALIASES["mossberg"]),
    Source("sig", "Sig Sauer safety center", "https://www.sigsauer.com/safety-center", MAKER_ALIASES["sig"]),
    Source("springfield", "Springfield Armory recalls", "https://support.springfield-armory.com/recalls", MAKER_ALIASES["springfield"]),
    Source("taurus_gx4", "Taurus GX4 safety notice", "https://www.taurususa.com/gx4safetynotice/", MAKER_ALIASES["taurus"], single=True),
    Source("remington_ammo", "Remington product warnings", "https://www.remington.com/safety-information/product-warnings.html", MAKER_ALIASES["remington"]),
    Source("remington_products", "Remington product recalls", "https://remingtonproducts.com/pages/product-recalls", MAKER_ALIASES["remington"]),
    Source("savage", "Savage Arms safety information", "https://savagearms.com/content/safety-information", MAKER_ALIASES["savage"]),
    Source("henry", "Henry recalls", "https://www.henryusa.com/recall/", MAKER_ALIASES["henry"], single=True),
    Source("tisas_recall", "Tisas 1911 recall 2024-0001 (reprint)", "https://www.thefirearmblog.com/blog/2024/02/01/safety-recall-tisas-1911-pistols/", MAKER_ALIASES["tisas"], single=True),
    Source("kimber", "Kimber safety notices", "https://www.kimberamerica.com/safety", MAKER_ALIASES["kimber"]),
    Source("cz_trap_combo", "CZ All-American Trap Combo recall", "https://www.czfirearms.com/en-us/safety-recall-notice-all-american-trap-combo", MAKER_ALIASES["cz"], single=True),
    Source("cz_single_trap", "CZ All-American Single Trap recall", "https://www.czfirearms.com/en-us/safety-recall-notice-all-american-single-trap", MAKER_ALIASES["cz"], single=True),
    Source("walther", "Walther recalls", "https://waltherarms.com/recalls", MAKER_ALIASES["walther"]),
    Source("colt", "Colt recalls", "https://www.colt.com/recalls/", MAKER_ALIASES["colt"]),
    Source("canik", "Canik / Century Arms safety notice", "https://www.canik.com/pages/severe-duty-upgrade", MAKER_ALIASES["canik"], single=True),
    Source("smokinggun", "Smoking Gun recalls and safety bulletins (all makers)", "https://smokinggun.org/recalls-safety-bulletins/"),
    Source("shootingwire", "ShootingWire safety notices (all makers)", "https://www.shootingwire.com/category/SAFETY%20NOTICES"),
    Source("sportsmans_guide", "Sportsman's Guide product safety recalls (all makers)", "https://www.sportsmansguide.com/customerservice/productsafetyrecalls"),
)

# Makers with no public recall or safety page that could be found. Their guns are
# only covered where an aggregate page above lists them.
NO_PAGE = ("Glock", "Beretta", "Derya", "Remington firearms (RemArms)")
