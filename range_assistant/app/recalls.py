"""Recall watch: best-effort matching of owned firearms against public recall pages.

There is no central recall API for firearms. Once a day (and on "Check now")
the add-on fetches a curated list of manufacturer pages (app/recall_sources.py),
turns each page into text blocks, and looks for a block that names one of the
firearms you own by make and model. A match is only a *possible* recall: the
page is the authority, and most notices cover a serial range.

Serial numbers never leave the add-on. Only public pages are fetched, and the
only thing sent to Home Assistant is a notification with the make, model, and
notice title.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Callable

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound
from app.recall_sources import MAKER_ALIASES, SOURCES, Source

log = logging.getLogger(__name__)

USER_AGENT = "RangeAssistant/1.7"
FETCH_TIMEOUT = 15
MAX_BYTES = 3_000_000
STATUS_KEY = "recall_status"

RECALL_TERMS = (
    "recall", "safety notice", "safety alert", "safety warning", "safety bulletin", "safety advisory",
    "safety update", "product warning", "stop using", "do not use", "do not fire", "voluntary upgrade",
    "severe duty upgrade",
)
# A model followed by one of these is probably a different variant (Shield vs Shield Plus).
VARIANT_WORDS = {"max", "ii", "iii", "iv", "plus", "ez", "pro", "xl", "x", "xs", "micro", "mini", "ultra", "elite", "sub"}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "head", "nav", "footer", "select", "option"}
_BLOCK_TAGS = {
    "p", "li", "tr", "div", "section", "article", "ul", "ol", "table", "thead", "tbody", "dd", "dt", "dl",
    "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr", "main", "aside", "header", "figure", "figcaption", "item", "entry",
}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_UNKNOWN_MODELS = {"unknown", "na", "n a", "none", "tbd"}


# --- text handling --------------------------------------------------------

def tokens(text: str) -> list[str]:
    """Lowercase alphanumeric tokens; & and trademark marks dropped; letters and digits split apart."""
    text = re.sub(r"[®™©℠]", "", text or "")  # before NFKD, which would turn ™ into "TM"
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower().replace("&", " ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"(?<=[a-z])(?=[0-9])|(?<=[0-9])(?=[a-z])", " ", text)
    return text.split()


def has_recall_term(text: str) -> bool:
    low = (text or "").lower()
    return any(term in low for term in RECALL_TERMS)


@dataclass
class Block:
    text: str
    heading: str
    href: str
    notice: str = ""  # title of the notice this text belongs to, when the page's data names it


class _BlockParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base = base_url
        self.blocks: list[Block] = []
        self.title = ""
        self._buf: list[str] = []
        self._href = ""
        self._skip = 0
        self._in_title = False
        self._heading_tag: str | None = None
        self._heading = ""

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", " ".join(self._buf)).strip()
        self._buf = []
        href, self._href = self._href, ""
        if not text:
            return
        if self._heading_tag is not None:
            self._heading = text[:200]
        self.blocks.append(Block(text, self._heading, href))

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag == "body":
            self._skip = 0  # a head that was never closed must not hide the page
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if self._skip:
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            if tag in _HEADINGS:
                self._heading_tag = tag
        elif tag in ("td", "th"):
            self._buf.append(" | ")
        elif tag == "a" and not self._href:
            href = dict(attrs).get("href") or ""
            self._href = safe_url(urllib.parse.urljoin(self.base, href)) or ""
        elif tag == "link" or tag == "guid":
            pass

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            if tag in _HEADINGS:
                self._heading_tag = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self._buf.append(data)


def safe_url(url: str) -> str | None:
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme.lower() in ("http", "https") and parts.netloc:
        return url
    return None


_JSON_SKIP_KEYS = {"navigation", "nav", "menu", "menus", "header", "footer", "image", "images", "sizes", "recaptcha", "gtm", "auth"}
_NEXT_DATA = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S | re.I)
_INERTIA = re.compile(r'data-page="([^"]*)"')


def _json_blocks(raw: str, base_url: str) -> list[Block]:
    """Text from JSON that a page embeds for its scripts (Next.js and Inertia sites render the list client-side)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    out: list[Block] = []
    budget = [4000]

    def link_for(node: dict) -> str:
        if not any(isinstance(v, str) and len(v) > 80 for v in node.values()):
            return ""  # only a node that carries the notice text names the notice's own page
        for key in ("url", "href", "link"):
            value = node.get(key)
            if isinstance(value, str) and value:
                found = safe_url(urllib.parse.urljoin(base_url, value))
                if found:
                    return found
        slug = node.get("slug")
        if isinstance(slug, str) and re.fullmatch(r"[A-Za-z0-9._~-]+", slug):
            return base_url.rstrip("/") + "/" + slug
        return ""

    def walk(node, heading: str, href: str, depth: int) -> None:
        if depth > 30 or budget[0] <= 0:
            return
        if isinstance(node, dict):
            title = node.get("title")
            if isinstance(title, str) and title.strip() and "<" not in title:
                heading = _clip(title, 200)
                href = link_for(node) or href
            for key, value in node.items():
                if key.lower() in _JSON_SKIP_KEYS:
                    continue
                walk(value, heading, href, depth + 1)
        elif isinstance(node, list):
            for item in node[:400]:
                walk(item, heading, href, depth + 1)
        elif isinstance(node, str) and len(node) > 20:
            budget[0] -= 1
            if "<" in node and ">" in node:
                for block in parse_blocks(node, base_url, with_json=False):
                    out.append(Block(block.text, heading or block.heading, href, heading))
            elif not node.startswith(("http://", "https://")):
                out.append(Block(re.sub(r"\s+", " ", node).strip(), heading, href, heading))

    walk(data, "", "", 0)
    return out


def parse_blocks(html: str, base_url: str, with_json: bool = True) -> list[Block]:
    parser = _BlockParser(base_url)
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # malformed markup: use whatever was parsed
        log.info("Recall page parse stopped early for %s", base_url)
    parser._flush()
    blocks = parser.blocks
    if with_json:
        import html as html_lib

        raws = [match.group(1) for match in _NEXT_DATA.finditer(html)]
        raws += [html_lib.unescape(match.group(1)) for match in _INERTIA.finditer(html)]
        for raw in raws[:3]:
            blocks.extend(_json_blocks(raw, base_url))
    return blocks


def page_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    if not match:
        return ""
    import html as html_lib

    return _clip(html_lib.unescape(re.sub(r"<[^>]+>", " ", match.group(1))), 140)


# --- matching -------------------------------------------------------------

def _find(block: list[str], needle: list[str]) -> bool:
    """True when `needle` appears in `block`, allowing up to two bare numbers between its words."""
    if not needle:
        return False
    size = len(needle)
    for start, word in enumerate(block):
        if word != needle[0]:
            continue
        pos, hit, skips = start, 0, 0
        while hit < size and pos < len(block):
            if block[pos] == needle[hit]:
                pos += 1
                hit += 1
            elif hit and skips < 2 and block[pos].isdigit():
                skips += 1
                pos += 1
            else:
                break
        if hit == size:
            following = block[pos] if pos < len(block) else ""
            if following in VARIANT_WORDS and following not in needle:
                continue  # "Shield" must not match "Shield Plus"
            return True
    return False


def maker_keys(make: str) -> set[str]:
    words = tokens(make)
    found = set()
    for key, aliases in MAKER_ALIASES.items():
        for alias in aliases:
            alias_words = alias.split()
            if words == alias_words or _contains(words, alias_words):
                found.add(key)
    return found


def _contains(words: list[str], sub: list[str]) -> bool:
    return any(words[i : i + len(sub)] == sub for i in range(len(words) - len(sub) + 1))


def _family(model: str) -> list[str]:
    """First word of a model like "TM22-A-18" when it mixes letters and digits ("TM22")."""
    first = re.split(r"[\s\-_/]+", model.strip())[0] if model.strip() else ""
    if len(first) >= 3 and re.search(r"[A-Za-z]", first) and re.search(r"\d", first):
        return tokens(first)
    return []


def _too_generic(model_words: list[str]) -> bool:
    return not model_words or all(word.isdigit() for word in model_words) or sum(len(word) for word in model_words) < 3


def block_matches(gun: dict, block: Block, source: Source) -> bool:
    """Does this block name this firearm? Conservative: the full model must appear."""
    model_words = tokens(gun.get("model") or "")
    if not model_words or " ".join(model_words) in _UNKNOWN_MODELS:
        return False
    body = tokens(block.text)
    if not (has_recall_term(block.text) or has_recall_term(block.heading)):
        return False
    scope = body + tokens(block.heading)
    keys = maker_keys(gun.get("make") or "")
    own_make = tokens(gun.get("make") or "")

    def make_present(words: list[str]) -> bool:
        if own_make and _contains(words, own_make):
            return True
        return any(_contains(words, alias.split()) for key in keys for alias in MAKER_ALIASES[key])

    if source.makes:
        # A maker's page is only checked against that maker's own firearms.
        source_keys = {key for key, aliases in MAKER_ALIASES.items() if set(aliases) & set(source.makes)}
        if not (keys & source_keys):
            return False
        if _too_generic(model_words) and not make_present(scope):
            return False
    elif not make_present(body):
        return False
    if _find(body, model_words):
        return True
    family = _family(gun.get("model") or "")
    return bool(family) and family != model_words and _find(body, family)


def _fingerprint(source_id: str, title: str) -> str:
    return hashlib.sha1(f"{source_id}|{' '.join(tokens(title))}".encode()).hexdigest()[:20]


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def find_hits(html: str, source: Source, firearms: list[dict]) -> list[dict]:
    """Matches for owned firearms on one page. One hit per notice title and firearm."""
    blocks = parse_blocks(html, source.url)
    found: dict[tuple[int, str], dict] = {}
    single_title = page_title(html) if source.single else ""
    per_gun: dict[int, int] = {}
    for block in blocks:
        if len(block.text) > 2500:
            continue
        text = re.sub(r"^[\s|]+|[\s|]+$", "", block.text)
        for gun in firearms:
            if (source.single and per_gun.get(gun["id"])) or per_gun.get(gun["id"], 0) >= 5:
                continue
            if not block_matches(gun, block, source):
                continue
            deep = block.href if block.href and block.href.rstrip("/") != source.url.rstrip("/") else ""
            specific_heading = block.heading if block.heading and _find(tokens(block.heading), tokens(gun.get("model") or "")) else ""
            if source.single:
                group, title, url = "page", single_title or block.heading or text, source.url
            elif " | " in block.text:  # a table row: the row says which notice it is
                clean = re.sub(r"https?://\S+|View Notice", "", text)
                clean = re.sub(r"(\s*\|\s*)+$", "", re.sub(r"\s+", " ", clean)).strip()
                group, title, url = " ".join(w for w in tokens(clean) if not w.isdigit()), clean, deep or source.url
            elif block.notice:
                group, title, url = block.notice, block.notice, deep or source.url
            elif deep:
                group, title, url = deep, (text if len(text) >= 25 else (block.heading or text)), deep
            elif specific_heading:
                group, title, url = specific_heading, specific_heading, source.url
            else:
                group, title, url = " ".join(w for w in tokens(text) if not w.isdigit()), text, source.url
            title = _clip(re.sub(r"\s*\|\s*", " · ", title).strip(" ·"), 140)
            fingerprint = _fingerprint(source.id, group)
            key = (gun["id"], fingerprint)
            if key in found:
                continue
            per_gun[gun["id"]] = per_gun.get(gun["id"], 0) + 1
            found[key] = {
                "firearm_id": gun["id"],
                "source_id": source.id,
                "source_name": source.name,
                "url": url,
                "title": title,
                "snippet": _clip(text, 300),
                "fingerprint": fingerprint,
            }
    return list(found.values())


# --- fetching -------------------------------------------------------------

def fetch_url(url: str, timeout: float = FETCH_TIMEOUT) -> str:
    """Return page text, or raise RuntimeError with a short reason ("HTTP 403", "timed out")."""
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.8,*/*;q=0.5", "Accept-Encoding": "identity"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            kind = (response.headers.get("Content-Type") or "").lower()
            charset = response.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from exc
    except TimeoutError as exc:
        raise RuntimeError("timed out") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        raise RuntimeError("timed out" if isinstance(reason, TimeoutError) else "could not connect") from exc
    except Exception as exc:  # anything else must not escape
        raise RuntimeError(exc.__class__.__name__) from exc
    if len(raw) > MAX_BYTES:
        raise RuntimeError("page too large")
    if kind and not any(word in kind for word in ("html", "xml", "text")):
        raise RuntimeError("not a web page")
    return raw.decode(charset, errors="replace")


# --- storage --------------------------------------------------------------

def owned_firearms(conn: sqlite3.Connection) -> list[dict]:
    return [
        {"id": row["id"], "make": row["make"], "model": row["model"]}
        for row in conn.execute("SELECT id, make, model FROM firearms WHERE status = 'owned' ORDER BY id")
    ]


def _get_status(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (STATUS_KEY,)).fetchone()
    if row is None:
        return {}
    try:
        data = json.loads(row["value"])
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _put_status(conn: sqlite3.Connection, status: dict) -> None:
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (STATUS_KEY, json.dumps(status)),
    )


def store_hits(conn: sqlite3.Connection, hits: list[dict]) -> list[dict]:
    """Insert hits we haven't seen (dismissed ones stay dismissed). Returns the new rows."""
    new = []
    now = utcnow_iso()
    with transaction(conn):
        for hit in hits:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO recall_hits
                  (firearm_id, source_id, source_name, url, title, snippet, fingerprint, first_seen, status, notified, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new', 0, ?)
                """,
                (hit["firearm_id"], hit["source_id"], hit["source_name"], hit["url"], hit["title"], hit["snippet"], hit["fingerprint"], now, now),
            )
            if cursor.rowcount:
                new.append({**hit, "id": int(cursor.lastrowid)})
    return new


def _hit_dict(row: sqlite3.Row) -> dict:
    label = " ".join(part for part in (row["make"], row["model"]) if part) or "Firearm"
    return {
        "id": row["id"],
        "firearm_id": row["firearm_id"],
        "firearm": label,
        "source_id": row["source_id"],
        "source_name": row["source_name"],
        "url": row["url"],
        "title": row["title"],
        "snippet": row["snippet"],
        "first_seen": row["first_seen"],
        "status": row["status"],
    }


def list_hits(conn: sqlite3.Connection, status: str | None = None) -> list[dict]:
    where, params = "", ()
    if status:
        where, params = "WHERE h.status = ?", (status,)
    rows = conn.execute(
        f"""
        SELECT h.*, f.make, f.model FROM recall_hits h
        JOIN firearms f ON f.id = h.firearm_id
        {where}
        ORDER BY h.first_seen DESC, h.id DESC
        """,
        params,
    ).fetchall()
    return [_hit_dict(row) for row in rows]


def new_hits(conn: sqlite3.Connection) -> list[dict]:
    """Hits to show in Needs attention: status new, firearm still owned."""
    rows = conn.execute(
        """
        SELECT h.*, f.make, f.model FROM recall_hits h
        JOIN firearms f ON f.id = h.firearm_id
        WHERE h.status = 'new' AND f.status = 'owned'
        ORDER BY h.first_seen DESC, h.id DESC
        """
    ).fetchall()
    return [_hit_dict(row) for row in rows]


def set_hit_status(conn: sqlite3.Connection, hit_id: int, status: str) -> dict:
    if status not in ("new", "dismissed", "not_mine"):
        raise BadInput("Unknown status")
    row = conn.execute("SELECT id FROM recall_hits WHERE id = ?", (hit_id,)).fetchone()
    if row is None:
        raise NotFound("Recall item not found")
    with transaction(conn):
        conn.execute("UPDATE recall_hits SET status = ?, updated_at = ? WHERE id = ?", (status, utcnow_iso(), hit_id))
    return next(item for item in list_hits(conn) if item["id"] == hit_id)


def status_summary(conn: sqlite3.Connection, running: bool = False) -> dict:
    saved = _get_status(conn)
    per_source = saved.get("sources") if isinstance(saved.get("sources"), dict) else {}
    sources = []
    for source in SOURCES:
        info = per_source.get(source.id) or {}
        sources.append(
            {
                "id": source.id,
                "name": source.name,
                "url": source.url,
                "host": urllib.parse.urlsplit(source.url).netloc,
                "ok": info.get("ok"),
                "error": info.get("error") or "",
            }
        )
    return {
        "checked_at": saved.get("checked_at"),
        "running": running,
        "sources": sources,
        "ok_count": sum(1 for item in sources if item["ok"]),
        "failed_count": sum(1 for item in sources if item["ok"] is False),
        "new_count": len(new_hits(conn)),
        "notify_ready": bool(saved.get("notify_service")),
    }


# --- Home Assistant notification (make, model and notice title only) --------

def _normalize_service(service: str) -> str | None:
    name = (service or "").strip().lower()
    if name.startswith("notify."):
        name = name[len("notify.") :]
    return name if re.fullmatch(r"[a-z0-9_]+", name) else None


def notify_ha(service: str, hits: list[dict], timeout: float = 5.0) -> bool:
    """Send one notification through the Supervisor. Never raises; never includes serial numbers."""
    name = _normalize_service(service)
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not name or not token or not hits:
        return False
    if len(hits) == 1:
        hit = hits[0]
        title = "Possible recall"
        message = f"{hit['firearm']}: {hit['title']} ({hit['source_name']})"
        url = hit["url"]
    else:
        title = f"{len(hits)} possible recalls"
        message = "; ".join(f"{hit['firearm']}: {hit['title']}" for hit in hits[:4])
        url = hits[0]["url"]
    payload = {"title": title, "message": _clip(message, 400), "data": {"url": url, "clickAction": url, "tag": "range_assistant_recall"}}
    base = os.environ.get("SUPERVISOR_URL", "http://supervisor").rstrip("/")
    request = urllib.request.Request(
        f"{base}/core/api/services/notify/{name}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            return True
    except Exception as exc:
        log.warning("Recall notification failed: %s", exc.__class__.__name__)
        return False


# --- the check itself -------------------------------------------------------

_running = threading.Lock()
_idle = threading.Event()
_idle.set()


def is_running() -> bool:
    return not _idle.is_set()


def wait_idle(timeout: float = 30.0) -> bool:
    return _idle.wait(timeout)


def run_check(
    db: Callable,
    notify_service: str = "",
    fetcher: Callable[[str], str] | None = None,
    sources=SOURCES,
    on_done: Callable[[], None] | None = None,
) -> dict:
    """Fetch every source, match, store, notify. `db(fn)` runs fn(conn) under the app's data lock.

    Never raises: failures are logged and shown per source in Settings.
    """
    fetcher = fetcher or fetch_url
    if not _running.acquire(blocking=False):
        return {"skipped": "already running"}
    _idle.clear()
    try:
        guns = db(owned_firearms)
        results: dict[str, dict] = {}
        found: list[dict] = []

        def one(source: Source):
            try:
                html = fetcher(source.url)
                hits = find_hits(html, source, guns) if guns else []
                return source, {"ok": True, "error": ""}, hits
            except Exception as exc:
                reason = str(exc) if isinstance(exc, RuntimeError) and str(exc) else exc.__class__.__name__
                log.warning("Recall source %s failed: %s", source.id, reason)
                return source, {"ok": False, "error": reason[:80]}, []

        with ThreadPoolExecutor(max_workers=4) as pool:
            for source, state, hits in pool.map(one, sources):
                results[source.id] = state
                found.extend(hits)

        def save(conn):
            fresh = store_hits(conn, found)
            status = _get_status(conn)
            status.update(checked_at=utcnow_iso(), sources=results, notify_service=bool(notify_service))
            with transaction(conn):
                _put_status(conn, status)
            shown = {item["id"]: item for item in list_hits(conn, "new")}
            return [shown[item["id"]] for item in fresh if item["id"] in shown]

        fresh = db(save)
        if fresh and notify_service:
            if notify_ha(notify_service, fresh):

                def mark(conn):
                    with transaction(conn):
                        conn.execute(
                            f"UPDATE recall_hits SET notified = 1 WHERE id IN ({','.join('?' for _ in fresh)})",
                            [item["id"] for item in fresh],
                        )

                db(mark)
        if on_done:
            try:
                on_done()
            except Exception:
                log.info("Recall on_done hook failed")
        return {"checked": len(results), "failed": sum(1 for v in results.values() if not v["ok"]), "new": len(fresh)}
    except Exception:
        log.exception("Recall check failed; the app keeps running")
        return {"error": "check failed"}
    finally:
        _running.release()
        _idle.set()


def start_check(db: Callable, notify_service: str = "", on_done: Callable[[], None] | None = None) -> bool:
    """Run a check in the background. False when one is already running."""
    if is_running():
        return False
    thread = threading.Thread(target=run_check, args=(db, notify_service, None, SOURCES, on_done), name="recall-check", daemon=True)
    _idle.clear()
    thread.start()
    return True


class DailyWatcher:
    """Checks about once a day. Starts a minute or two after launch, then re-evaluates hourly."""

    def __init__(
        self,
        db: Callable,
        notify_service: str = "",
        first_delay: float = 90.0,
        interval: float = 3600.0,
        on_done: Callable[[], None] | None = None,
        enabled: Callable[[], bool] | None = None,
    ):
        self.db = db
        self.on_done = on_done
        self.enabled = enabled
        self.notify_service = notify_service
        self.first_delay = first_delay
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="recall-watch", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _is_enabled(self) -> bool:
        """The Features switch can change at any time, so it is read on every pass."""
        if self.enabled is None:
            return True
        try:
            return bool(self.enabled())
        except Exception:
            log.exception("Could not read the Recall watch switch; skipping this pass")
            return False

    def _due(self) -> bool:
        from datetime import datetime, timedelta, timezone

        try:
            saved = self.db(_get_status).get("checked_at")
            if not saved:
                return True
            when = datetime.fromisoformat(saved.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) - when >= timedelta(hours=23)
        except Exception:
            return True

    def _loop(self) -> None:
        if self._stop.wait(self.first_delay):
            return
        while not self._stop.is_set():
            try:
                if self._is_enabled() and self._due():
                    run_check(self.db, self.notify_service, on_done=self.on_done)
            except Exception:
                log.exception("Recall watcher loop error")
            if self._stop.wait(self.interval):
                return
