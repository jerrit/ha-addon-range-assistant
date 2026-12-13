"""Price watch: a daily check of wish-list links.

A watched link is fetched once a day with a plain request (no browser, no
tricks). The price is read from the product data stores publish for search
engines (schema.org JSON-LD), or from price meta tags. Stores that refuse
automated requests are reported as Blocked; nothing tries to get around that.

Alerts, each sent once:
- price_drop: cheaper than the last check (and, when a target is set, whether
  it is now at or under the target)
- out_of_stock / back_in_stock
- not_found: the page is gone (404/410, or it now redirects to the home or a
  search page)
- no_price: the page loads but no longer shows a price
- blocked / down: refused or unreachable, only after FAIL_LIMIT checks in a row
- back: a link that was reported as a problem works again
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from app.db import transaction, utcnow_iso
from app.errors import BadInput, NotFound

log = logging.getLogger(__name__)

USER_AGENT = "RangeAssistant/1.7 (price watch)"
FETCH_TIMEOUT = 15
MAX_BYTES = 4_000_000
FAIL_LIMIT = 3
HISTORY_KEEP = 60
STATUSES = ("ok", "not_found", "no_price", "blocked", "down")
PROBLEMS = ("not_found", "no_price", "blocked", "down")
_SLOW_PROBLEMS = ("blocked", "down")
PAGE_ONLY = ("price_up",)  # stores have bad days: wait for FAIL_LIMIT in a row
_CHALLENGE_TITLES = ("just a moment", "attention required", "access denied", "pardon our interruption", "are you a robot", "captcha", "security check")
STATUS_TEXT = {
    "ok": "OK",
    "not_found": "Page not found",
    "no_price": "No price on the page",
    "blocked": "Blocked: the store refuses automatic checks",
    "down": "Store not reachable",
}


class FetchFailed(Exception):
    def __init__(self, status: str, note: str):
        super().__init__(note)
        self.status = status
        self.note = note


# --- fetching ---------------------------------------------------------------

def _check_public(url: str) -> None:
    """Only public http(s) addresses. Keeps a link from reaching Home Assistant or the local network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchFailed("not_found", "Not a web address")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise FetchFailed("down", "Store address not found") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            raise FetchFailed("not_found", "Only public store pages can be watched")


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _title(text: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", text[:200_000], re.IGNORECASE | re.DOTALL)
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


def _is_challenge(text: str) -> bool:
    title = _title(text).lower()
    return any(word in title for word in _CHALLENGE_TITLES)


def fetch(url: str, timeout: float = FETCH_TIMEOUT) -> tuple[str, str]:
    """(final URL, page text), or FetchFailed with a status and a short note."""
    _check_public(url)
    opener = urllib.request.build_opener(_PublicRedirects)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", "Accept-Encoding": "identity"},
    )
    deadline = time.monotonic() + timeout * 3
    try:
        with opener.open(request, timeout=timeout) as response:
            chunks, size = [], 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_BYTES:
                    raise FetchFailed("no_price", "Page too large")
                if time.monotonic() > deadline:
                    raise FetchFailed("down", "Timed out")
            final = response.geturl()
            charset = response.headers.get_content_charset() or "utf-8"
    except FetchFailed:
        raise
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(200_000).decode("utf-8", "replace")
        except Exception:
            body = ""
        if exc.code in (404, 410):
            raise FetchFailed("not_found", f"HTTP {exc.code}") from exc
        if exc.code in (401, 403, 429) or _is_challenge(body):
            raise FetchFailed("blocked", f"HTTP {exc.code}") from exc
        raise FetchFailed("down", f"HTTP {exc.code}") from exc
    except TimeoutError as exc:
        raise FetchFailed("down", "Timed out") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, FetchFailed):
            raise exc.reason from exc
        raise FetchFailed("down", "Timed out" if isinstance(exc.reason, TimeoutError) else "Could not connect") from exc
    except Exception as exc:  # nothing may escape into the watcher thread
        raise FetchFailed("down", exc.__class__.__name__) from exc
    text = b"".join(chunks).decode(charset, errors="replace")
    if _is_challenge(text):
        raise FetchFailed("blocked", "Bot check page")
    return final, text


def moved_away(original: str, final: str) -> bool:
    """A product URL that now lands on the home page or a search page: the listing is gone."""
    before = urllib.parse.urlsplit(original)
    after = urllib.parse.urlsplit(final)
    if before.path.rstrip("/") == after.path.rstrip("/"):
        return False
    path = after.path.lower()
    return path in ("", "/") or "/search" in path or path.endswith("/s") or "searchterm=" in after.query.lower()


# --- reading the price -------------------------------------------------------

def _to_cents(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace(",", "").replace("$", "").replace("USD", "").strip()
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount <= 0 or amount > 1_000_000:
        return None
    return int((amount * 100).to_integral_value())


def _types(node: dict) -> set[str]:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return {str(item).rsplit("/", 1)[-1] for item in kinds if item}


def _availability(value) -> int | None:
    text = str(value or "").rsplit("/", 1)[-1].lower()
    if text in ("instock", "limitedavailability", "onlineonly", "instoreonly", "preorder", "presale"):
        return 1
    if text in ("outofstock", "soldout", "discontinued", "backorder"):
        return 0
    return None


def _offers(node, found: list[dict], depth: int = 0) -> None:
    if depth > 12:
        return
    if isinstance(node, list):
        for item in node[:200]:
            _offers(item, found, depth + 1)
        return
    if not isinstance(node, dict):
        return
    kinds = _types(node)
    if kinds & {"Offer", "AggregateOffer"}:
        price = node.get("price")
        if price is None and isinstance(node.get("priceSpecification"), dict):
            price = node["priceSpecification"].get("price")
        if price is None:
            price = node.get("lowPrice")
        cents = _to_cents(price)
        if cents is not None:
            currency = str(node.get("priceCurrency") or (node.get("priceSpecification") or {}).get("priceCurrency") or "").upper()
            found.append({"price_cents": cents, "currency": currency, "in_stock": _availability(node.get("availability"))})
    for key, value in node.items():
        if key in ("offers", "@graph", "hasVariant", "mainEntity", "itemListElement", "item") or isinstance(value, (dict, list)):
            _offers(value, found, depth + 1)


_LD_JSON = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)
_META = re.compile(
    r"<meta[^>]+(?:property|name|itemprop)=[\"'](?:product:price:amount|og:price:amount|price)[\"'][^>]*content=[\"']([^\"']+)[\"']",
    re.IGNORECASE,
)
_META_REVERSED = re.compile(
    r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]*(?:property|name|itemprop)=[\"'](?:product:price:amount|og:price:amount|price)[\"']",
    re.IGNORECASE,
)


def parse_price(html: str) -> dict | None:
    """{"price_cents", "currency", "in_stock"} from the page's product data, or None."""
    found: list[dict] = []
    for block in _LD_JSON.findall(html):
        text = block.strip().removeprefix("<!--").removesuffix("-->").strip()
        text = text.removeprefix("//<![CDATA[").removesuffix("//]]>").strip()
        try:
            _offers(json.loads(text), found)
        except ValueError:
            continue
    if found:
        usd = [item for item in found if item["currency"] in ("", "USD")] or found
        stocked = [item for item in usd if item["in_stock"] == 1]
        best = min(stocked or usd, key=lambda item: item["price_cents"])
        states = {item["in_stock"] for item in usd}
        in_stock = 1 if 1 in states else 0 if states == {0} else None
        return {"price_cents": best["price_cents"], "currency": best["currency"] or "USD", "in_stock": in_stock}
    for pattern in (_META, _META_REVERSED):
        match = pattern.search(html)
        if match and (cents := _to_cents(match.group(1))) is not None:
            return {"price_cents": cents, "currency": "USD", "in_stock": None}
    return None


def look_up(url: str, fetcher: Callable[[str], tuple[str, str]] = fetch) -> dict:
    """One check of one URL: {"status", "note", "price_cents", "currency", "in_stock"}."""
    try:
        final, html = fetcher(url)
    except FetchFailed as exc:
        return {"status": exc.status, "note": exc.note}
    if moved_away(url, final):
        return {"status": "not_found", "note": "Now goes to the store's home or search page"}
    price = parse_price(html)
    if price is None:
        return {"status": "no_price", "note": "No price found on the page"}
    return {"status": "ok", "note": "", **price}


# --- deciding what changed ---------------------------------------------------

def money(cents: int | None) -> str:
    return "" if cents is None else f"${cents / 100:,.2f}"


def evaluate(link: dict, result: dict, target_cents: int | None) -> tuple[dict, list[tuple[str, str, int | None]]]:
    """Column updates for the link, and alerts as (kind, message, price_cents)."""
    status = result["status"]
    now = utcnow_iso()
    updates: dict = {"checked_at": now, "price_note": result.get("note", "")}
    alerts: list[tuple[str, str, int | None]] = []
    first = not link.get("price_status")
    if status == "ok":
        price = result["price_cents"]
        before = link.get("price_cents")
        updates.update(
            price_status="ok", price_cents=price, price_currency=result.get("currency") or "USD",
            in_stock=result.get("in_stock"), fail_count=0,
            low_cents=min(price, link["low_cents"]) if link.get("low_cents") is not None else price,
        )
        if link.get("problem_alerted"):
            alerts.append(("back", f"Working again: {money(price)}", price))
            updates["problem_alerted"] = ""
        if not first and before is not None and price < before:
            text = f"Now {money(price)}, was {money(before)}"
            if target_cents is not None and price <= target_cents:
                text += f". At or under your {money(target_cents)} target"
            alerts.append(("price_drop", text, price))
        elif not first and target_cents is not None and price <= target_cents and (before is None or before > target_cents):
            alerts.append(("price_drop", f"{money(price)}, at or under your {money(target_cents)} target", price))
        elif not first and before is not None and price > before:
            alerts.append(("price_up", f"Now {money(price)}, was {money(before)}", price))
        stock_before = link.get("in_stock")
        stock_now = result.get("in_stock")
        if not first and stock_before == 1 and stock_now == 0:
            alerts.append(("out_of_stock", f"Out of stock at {money(price)}", price))
        elif not first and stock_before == 0 and stock_now == 1:
            alerts.append(("back_in_stock", f"Back in stock at {money(price)}", price))
        return updates, alerts
    fails = int(link.get("fail_count") or 0) + 1
    updates.update(price_status=status, fail_count=fails)
    ready = fails >= FAIL_LIMIT if status in _SLOW_PROBLEMS else True
    if ready and link.get("problem_alerted") != status:
        updates["problem_alerted"] = status
        alerts.append((status, f"{STATUS_TEXT[status]}{' (' + result.get('note') + ')' if result.get('note') else ''}", None))
    return updates, alerts


# --- storage -----------------------------------------------------------------

def link_fields(row: sqlite3.Row) -> dict:
    keys = row.keys()
    get = lambda key, default=None: row[key] if key in keys else default
    status = get("price_status", "") or ""
    return {
        "watch": bool(get("watch", 0)),
        "price_status": status,
        "price_status_text": STATUS_TEXT.get(status, ""),
        "price": None if get("price_cents") is None else get("price_cents") / 100,
        "low_price": None if get("low_cents") is None else get("low_cents") / 100,
        "in_stock": None if get("in_stock") is None else bool(get("in_stock")),
        "checked_at": get("checked_at"),
        "price_note": get("price_note", "") or "",
        "fail_count": int(get("fail_count", 0) or 0),
    }


def history(conn: sqlite3.Connection, link_id: int, limit: int = 12) -> list[dict]:
    rows = conn.execute(
        "SELECT checked_at, price_cents, in_stock FROM price_history WHERE link_id = ? ORDER BY checked_at DESC, id DESC LIMIT ?",
        (link_id, limit),
    ).fetchall()
    return [{"checked_at": row["checked_at"], "price": row["price_cents"] / 100, "in_stock": row["in_stock"]} for row in rows]


def _link_row(conn: sqlite3.Connection, link_id: int) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT l.*, w.name AS wish_name, w.target_price_cents, w.status AS wish_status
        FROM wishlist_links l JOIN wishlist w ON w.id = l.wish_id WHERE l.id = ?
        """,
        (link_id,),
    ).fetchone()
    if row is None:
        raise NotFound("That link is gone")
    return row


def set_watch(conn: sqlite3.Connection, link_id: int, on: bool) -> None:
    _link_row(conn, link_id)
    with transaction(conn):
        if on:
            conn.execute("UPDATE wishlist_links SET watch = 1 WHERE id = ?", (link_id,))
        else:
            # Off clears the open alerts for it; the history stays for if it is turned back on.
            conn.execute("UPDATE wishlist_links SET watch = 0, problem_alerted = '', fail_count = 0 WHERE id = ?", (link_id,))
            conn.execute("UPDATE price_alerts SET seen = 1 WHERE link_id = ?", (link_id,))


def record(conn: sqlite3.Connection, link_id: int, result: dict) -> list[dict]:
    """Save one check. Returns the new alerts, ready to send."""
    row = _link_row(conn, link_id)
    link = dict(row)
    updates, alerts = evaluate(link, result, row["target_price_cents"])
    now = updates["checked_at"]
    created = []
    with transaction(conn):
        assignments = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(f"UPDATE wishlist_links SET {assignments} WHERE id = ?", [*updates.values(), link_id])
        if result["status"] == "ok":
            conn.execute(
                "INSERT INTO price_history (link_id, checked_at, price_cents, in_stock) VALUES (?, ?, ?, ?)",
                (link_id, now, result["price_cents"], result.get("in_stock")),
            )
            conn.execute(
                "DELETE FROM price_history WHERE link_id = ? AND id NOT IN (SELECT id FROM price_history WHERE link_id = ? ORDER BY checked_at DESC, id DESC LIMIT ?)",
                (link_id, link_id, HISTORY_KEEP),
            )
        for kind, message, cents in alerts:
            if kind == "back":
                conn.execute("UPDATE price_alerts SET seen = 1 WHERE link_id = ? AND kind IN ('not_found','no_price','blocked','down')", (link_id,))
            cursor = conn.execute(
                "INSERT INTO price_alerts (link_id, kind, message, price_cents, created_at) VALUES (?, ?, ?, ?, ?)",
                (link_id, kind, message, cents, now),
            )
            created.append({"id": cursor.lastrowid, "kind": kind, "message": message, "wish_id": row["wish_id"], "wish": row["wish_name"], "url": row["url"]})
    return created


def link_view(conn: sqlite3.Connection, link_id: int) -> dict:
    row = _link_row(conn, link_id)
    return {"id": row["id"], "wish_id": row["wish_id"], "title": row["title"], "url": row["url"], **link_fields(row), "history": history(conn, link_id)}


ALERT_TITLES = {
    "price_drop": "Price drop",
    "price_up": "Price up",
    "out_of_stock": "Out of stock",
    "back_in_stock": "Back in stock",
    "not_found": "Link gone",
    "no_price": "No price",
    "blocked": "Link blocked",
    "down": "Store not reachable",
    "back": "Link working again",
}


def open_alerts(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT a.*, l.url, l.title AS link_title, l.wish_id, w.name AS wish_name
        FROM price_alerts a
        JOIN wishlist_links l ON l.id = a.link_id
        JOIN wishlist w ON w.id = l.wish_id
        WHERE a.seen = 0 AND l.watch = 1 AND w.status = 'wanted'
        ORDER BY a.created_at DESC, a.id DESC
        """
    ).fetchall()
    return [
        {
            "id": row["id"], "kind": row["kind"], "title": f"{ALERT_TITLES.get(row['kind'], 'Price watch')}: {row['wish_name']}",
            "message": row["message"], "wish_id": row["wish_id"], "url": row["url"],
            "host": urllib.parse.urlsplit(row["url"]).hostname or "", "created_at": row["created_at"],
        }
        for row in rows
    ]


def dismiss(conn: sqlite3.Connection, alert_id: int) -> None:
    with transaction(conn):
        if conn.execute("UPDATE price_alerts SET seen = 1 WHERE id = ?", (alert_id,)).rowcount == 0:
            raise NotFound("That alert is gone")


def due_links(conn: sqlite3.Connection, now: datetime | None = None) -> list[int]:
    cutoff = ((now or datetime.now(UTC)) - timedelta(hours=23)).strftime("%Y-%m-%dT%H:%M:%S")
    rows = conn.execute(
        """
        SELECT l.id FROM wishlist_links l JOIN wishlist w ON w.id = l.wish_id
        WHERE l.watch = 1 AND w.status = 'wanted' AND (l.checked_at IS NULL OR l.checked_at < ?)
        ORDER BY l.checked_at IS NOT NULL, l.checked_at, l.id
        """,
        (cutoff,),
    ).fetchall()
    return [row["id"] for row in rows]


# --- notifications -----------------------------------------------------------

def notify_ha(service: str, alerts: list[dict], timeout: float = 5.0) -> bool:
    """One Home Assistant notification for a batch of alerts. Never raises."""
    from app.recalls import _normalize_service

    name = _normalize_service(service)
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not name or not token or not alerts:
        return False
    if len(alerts) == 1:
        alert = alerts[0]
        title = f"{ALERT_TITLES.get(alert['kind'], 'Price watch')}: {alert['wish']}"
        message = alert["message"]
    else:
        title = f"Price watch: {len(alerts)} updates"
        message = "; ".join(f"{alert['wish']}: {alert['message']}" for alert in alerts[:5])
    payload = {"title": title[:120], "message": message[:400], "data": {"url": alerts[0]["url"], "clickAction": alerts[0]["url"], "tag": "range_assistant_price"}}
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
        log.warning("Price watch notification failed: %s", exc.__class__.__name__)
        return False


# --- checking ------------------------------------------------------------------

_running = threading.Lock()


def check_one(db: Callable, link_id: int, fetcher: Callable[[str], tuple[str, str]] = fetch) -> list[dict]:
    """Fetch outside the data lock, then save. Returns the new alerts."""
    url = db(lambda conn: _link_row(conn, link_id)["url"])
    result = look_up(url, fetcher)
    return db(lambda conn: record(conn, link_id, result))


def run_due(
    db: Callable,
    notify_service: str = "",
    fetcher: Callable[[str], tuple[str, str]] = fetch,
    pause: float = 3.0,
    stop: threading.Event | None = None,
) -> int:
    """Check every watched link that is due. Returns how many were checked."""
    if not _running.acquire(blocking=False):
        return 0
    try:
        ids = db(due_links)
        sent: list[dict] = []
        for index, link_id in enumerate(ids):
            if stop is not None and stop.is_set():
                break
            if index and pause:
                time.sleep(pause)  # one store page at a time, a few seconds apart
            try:
                sent.extend(check_one(db, link_id, fetcher))
            except NotFound:
                continue
            except Exception:
                log.exception("Price check failed for link %s", link_id)
        # Price increases show on the Wish list page only; everything else also goes to the phone.
        sent = [alert for alert in sent if alert["kind"] not in PAGE_ONLY]
        if sent:
            notify_ha(notify_service, sent)
        return len(ids)
    finally:
        _running.release()


class DailyWatcher(threading.Thread):
    """Looks for due links a few minutes after start, then hourly. Each link is checked about once a day."""

    def __init__(self, db: Callable, notify_service: str = "", enabled: Callable[[], bool] | None = None,
                 on_done: Callable[[], None] | None = None, first_delay: float = 180.0, interval: float = 3600.0):
        super().__init__(name="price-watch", daemon=True)
        self.db = db
        self.notify_service = notify_service
        self.enabled = enabled
        self.on_done = on_done
        self.first_delay = first_delay
        self.interval = interval
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        if self._stop.wait(self.first_delay):
            return
        while not self._stop.is_set():
            try:
                active = self.enabled is None or self.enabled()
                if active and run_due(self.db, self.notify_service, stop=self._stop) and self.on_done:
                    self.on_done()
            except Exception:
                log.exception("Price watch loop error")
            if self._stop.wait(self.interval):
                return


def validate_watch(payload) -> bool:
    if not isinstance(payload, dict) or not isinstance(payload.get("watch"), bool):
        raise BadInput("Send watch: true or false")
    return payload["watch"]
