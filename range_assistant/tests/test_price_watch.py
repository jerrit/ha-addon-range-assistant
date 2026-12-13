"""Price watch on wish-list links. A fake store stands in for the network."""

import json

import pytest

from app import price_watch
from app.price_watch import FetchFailed, evaluate, look_up, moved_away, parse_price


def _page(price, availability="https://schema.org/InStock", currency="USD"):
    data = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Ruger LCP .380 Auto Pistol",
        "offers": [{"@type": "Offer", "price": price, "priceCurrency": currency, "availability": availability}],
    }
    return f'<html><head><title>Ruger LCP | Store</title><script type="application/ld+json">{json.dumps(data)}</script></head><body>Hi</body></html>'


# --- reading pages --------------------------------------------------------------

def test_reads_schema_org_offer_like_academy():
    assert parse_price(_page(199.99)) == {"price_cents": 19999, "currency": "USD", "in_stock": 1}
    assert parse_price(_page("$1,049.00", "OutOfStock"))["price_cents"] == 104900
    assert parse_price(_page("189.99", "https://schema.org/OutOfStock"))["in_stock"] == 0


def test_reads_graph_aggregate_offer_and_meta_tags():
    graph = {"@graph": [{"@type": ["Product"], "offers": {"@type": "AggregateOffer", "lowPrice": "449.5", "priceCurrency": "USD"}}]}
    html = f'<script type="application/ld+json">{json.dumps(graph)}</script>'
    assert parse_price(html)["price_cents"] == 44950
    assert parse_price('<meta property="product:price:amount" content="329.00">')["price_cents"] == 32900
    assert parse_price('<meta content="12.5" itemprop="price">')["price_cents"] == 1250
    assert parse_price("<html><title>No price here</title></html>") is None
    assert parse_price('<script type="application/ld+json">{not json</script>') is None


def test_lowest_in_stock_offer_wins():
    data = {"@type": "Product", "offers": [
        {"@type": "Offer", "price": 150, "availability": "OutOfStock", "priceCurrency": "USD"},
        {"@type": "Offer", "price": 175, "availability": "InStock", "priceCurrency": "USD"},
    ]}
    found = parse_price(f'<script type="application/ld+json">{json.dumps(data)}</script>')
    assert found == {"price_cents": 17500, "currency": "USD", "in_stock": 1}


def test_look_up_statuses():
    url = "https://store.example/p/ruger-lcp"
    assert look_up(url, lambda _u: (url, _page(199.99)))["status"] == "ok"
    assert look_up(url, lambda _u: (url, "<html>nothing</html>"))["status"] == "no_price"
    assert look_up(url, lambda _u: ("https://store.example/", _page(1)))["status"] == "not_found"

    def blocked(_u):
        raise FetchFailed("blocked", "HTTP 403")

    assert look_up(url, blocked) == {"status": "blocked", "note": "HTTP 403"}


def test_moved_away():
    assert moved_away("https://s.example/p/lcp", "https://s.example/")
    assert moved_away("https://s.example/p/lcp", "https://s.example/search?q=lcp")
    assert not moved_away("https://s.example/p/lcp", "https://s.example/p/lcp/")
    assert not moved_away("https://s.example/p/lcp", "https://s.example/p/ruger-lcp-380")


@pytest.mark.parametrize("url", ["http://127.0.0.1:8099/api/firearms", "http://localhost/", "http://192.168.0.5/", "http://supervisor/core/api/states", "ftp://example.com/x"])
def test_only_public_pages_can_be_fetched(url):
    with pytest.raises(FetchFailed):
        price_watch._check_public(url)


def test_challenge_pages_count_as_blocked():
    assert price_watch._is_challenge("<html><head><title>Just a moment...</title>")
    assert price_watch._is_challenge("<TITLE>Access Denied</TITLE>")
    assert not price_watch._is_challenge("<title>Ruger LCP | Academy</title>")


# --- deciding alerts -----------------------------------------------------------------

def _link(**extra):
    base = {"price_status": "ok", "price_cents": 19999, "low_cents": 19999, "in_stock": 1, "fail_count": 0, "problem_alerted": ""}
    base.update(extra)
    return base


def test_first_check_never_alerts():
    updates, alerts = evaluate({"price_status": ""}, {"status": "ok", "price_cents": 19999, "in_stock": 1}, 15000)
    assert alerts == [] and updates["price_cents"] == 19999 and updates["low_cents"] == 19999


def test_price_drop_and_target():
    _updates, alerts = evaluate(_link(), {"status": "ok", "price_cents": 18999, "in_stock": 1}, None)
    assert alerts == [("price_drop", "Now $189.99, was $199.99", 18999)]
    _updates, alerts = evaluate(_link(), {"status": "ok", "price_cents": 17999, "in_stock": 1}, 18000)
    assert alerts[0][0] == "price_drop" and "at or under your $180.00 target" in alerts[0][1].lower()
    _updates, alerts = evaluate(_link(), {"status": "ok", "price_cents": 21999, "in_stock": 1}, None)
    assert alerts == [("price_up", "Now $219.99, was $199.99", 21999)]
    _updates, alerts = evaluate(_link(), {"status": "ok", "price_cents": 19999, "in_stock": 1}, None)
    assert alerts == []


def test_stock_changes():
    assert evaluate(_link(), {"status": "ok", "price_cents": 19999, "in_stock": 0}, None)[1][0][0] == "out_of_stock"
    assert evaluate(_link(in_stock=0), {"status": "ok", "price_cents": 19999, "in_stock": 1}, None)[1][0][0] == "back_in_stock"


def test_gone_and_no_price_alert_once_right_away():
    updates, alerts = evaluate(_link(), {"status": "not_found", "note": "HTTP 404"}, None)
    assert alerts[0][0] == "not_found" and updates["problem_alerted"] == "not_found"
    assert evaluate(_link(price_status="not_found", problem_alerted="not_found", fail_count=1), {"status": "not_found"}, None)[1] == []
    assert evaluate(_link(), {"status": "no_price"}, None)[1][0][0] == "no_price"


def test_blocked_waits_for_three_in_a_row_then_back():
    link = _link()
    for expected in ([], [], ["blocked"]):
        updates, alerts = evaluate(link, {"status": "blocked", "note": "HTTP 403"}, None)
        assert [kind for kind, _m, _c in alerts] == expected
        link.update(updates)
    assert evaluate(link, {"status": "blocked"}, None)[1] == []  # once only
    updates, alerts = evaluate(link, {"status": "ok", "price_cents": 19999, "in_stock": 1}, None)
    assert alerts[0][0] == "back" and updates["problem_alerted"] == "" and updates["fail_count"] == 0


# --- through the API -------------------------------------------------------------------

class FakeStore:
    def __init__(self):
        self.pages: dict[str, object] = {}

    def __call__(self, url, timeout=15):
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return url, page


@pytest.fixture
def store(monkeypatch):
    fake = FakeStore()
    monkeypatch.setattr(price_watch, "fetch", fake)
    monkeypatch.setattr(price_watch.check_one, "__defaults__", (fake,))
    monkeypatch.setattr(price_watch.run_due, "__defaults__", ("", fake, 0.0, None))
    return fake


def _wish(http, url, target=None):
    body = {"name": "Ruger LCP", "kind": "gun", "links": [{"title": "Academy", "url": url}]}
    if target is not None:
        body["target_price"] = target
    wish = http.post("/api/wishlist", json=body).json()
    return wish, wish["links"][0]["id"]


def _db(data_dir):
    from app.db import connect

    def run(fn):
        conn = connect(data_dir / "range_assistant.db")
        try:
            return fn(conn)
        finally:
            conn.close()

    return run


def test_watch_checks_right_away_and_daily_run_alerts(client, store):
    http, data = client
    url = "https://store.example/p/ruger-lcp"
    store.pages[url] = _page(199.99)
    wish, link_id = _wish(http, url, target=180)
    link = http.post(f"/api/price-watch/links/{link_id}", json={"watch": True}).json()
    assert link["watch"] and link["price_status"] == "ok" and link["price"] == 199.99 and link["in_stock"] is True
    assert link["history"][0]["price"] == 199.99

    store.pages[url] = _page(179.99)
    db = _db(data)
    db(lambda conn: conn.execute("UPDATE wishlist_links SET checked_at = '2000-01-01T00:00:00+00:00'"))
    assert price_watch.run_due(db, fetcher=store, pause=0) == 1
    home = http.get("/api/dashboard").json()
    assert home["price_alerts"] == 1
    assert not [item for item in home["needs_attention"] if item["type"] == "price"]  # Home shows nothing from the wish list
    drops = http.get("/api/price-watch/alerts").json()
    assert len(drops) == 1 and drops[0]["kind"] == "price_drop" and "$180.00 target" in drops[0]["message"]
    assert http.post(f"/api/price-watch/alerts/{drops[0]['id']}/dismiss").status_code == 204
    assert http.get("/api/price-watch/alerts").json() == []

    detail = http.get(f"/api/wishlist/{wish['id']}").json()["links"][0]
    assert detail["low_price"] == 179.99 and [row["price"] for row in detail["history"]] == [179.99, 199.99]


def test_not_due_links_are_left_alone(client, store):
    http, data = client
    url = "https://store.example/p/a"
    store.pages[url] = _page(10)
    _, link_id = _wish(http, url)
    http.post(f"/api/price-watch/links/{link_id}", json={"watch": True})
    assert price_watch.run_due(_db(data), fetcher=store, pause=0) == 0


def test_blocked_store_shows_status_without_alerting_on_first_check(client, store):
    http, _data = client
    url = "https://blocked.example/p/lcp"
    store.pages[url] = FetchFailed("blocked", "HTTP 403")
    _, link_id = _wish(http, url)
    link = http.post(f"/api/price-watch/links/{link_id}", json={"watch": True}).json()
    assert link["price_status"] == "blocked" and link["price_status_text"].startswith("Blocked")
    assert http.get("/api/dashboard").json()["price_alerts"] == 0


def test_editing_a_wish_keeps_the_watch_and_history(client, store):
    http, _data = client
    url = "https://store.example/p/keep"
    store.pages[url] = _page(50)
    wish, link_id = _wish(http, url)
    http.post(f"/api/price-watch/links/{link_id}", json={"watch": True})
    edited = http.patch(f"/api/wishlist/{wish['id']}", json={"links": [{"title": "Renamed", "url": url}, {"title": "Other", "url": "https://other.example/x"}]}).json()
    kept = edited["links"][0]
    assert kept["id"] == link_id and kept["title"] == "Renamed" and kept["watch"] and kept["history"]
    assert edited["links"][1]["watch"] is False


def test_turning_watch_off_clears_its_alerts(client, store):
    http, _data = client
    url = "https://store.example/p/off"
    store.pages[url] = _page(100)
    _, link_id = _wish(http, url)
    http.post(f"/api/price-watch/links/{link_id}", json={"watch": True})
    store.pages[url] = "<html>gone price</html>"
    http.post(f"/api/price-watch/links/{link_id}/check")
    assert http.get("/api/dashboard").json()["price_alerts"] == 1
    http.post(f"/api/price-watch/links/{link_id}", json={"watch": False})
    assert http.get("/api/dashboard").json()["price_alerts"] == 0


def test_feature_switch_and_bad_input(client, store):
    http, _data = client
    url = "https://store.example/p/sw"
    store.pages[url] = _page(10)
    _, link_id = _wish(http, url)
    assert http.post(f"/api/price-watch/links/{link_id}", json={"watch": "yes"}).status_code == 400
    assert http.post("/api/price-watch/links/9999", json={"watch": True}).status_code == 404
    http.patch("/api/features", json={"features": {"price_watch": False}})
    assert http.post(f"/api/price-watch/links/{link_id}", json={"watch": True}).status_code == 404


def test_price_watch_survives_backup_restore(client, store):
    http, _data = client
    url = "https://store.example/p/backup"
    store.pages[url] = _page(75)
    wish, link_id = _wish(http, url)
    http.post(f"/api/price-watch/links/{link_id}", json={"watch": True})
    zipped = http.get("/api/export").content
    http.post(f"/api/price-watch/links/{link_id}", json={"watch": False})
    assert http.post("/api/import", files={"file": ("b.zip", zipped, "application/zip")}).status_code == 200
    link = http.get(f"/api/wishlist/{wish['id']}").json()["links"][0]
    assert link["watch"] and link["price"] == 75 and link["history"]


def test_price_up_shows_on_the_page_but_is_not_sent_to_the_phone(client, store, monkeypatch):
    http, data = client
    url = "https://store.example/p/up"
    store.pages[url] = _page(100)
    _, link_id = _wish(http, url)
    http.post(f"/api/price-watch/links/{link_id}", json={"watch": True})
    sent = []
    monkeypatch.setattr(price_watch, "notify_ha", lambda service, alerts, timeout=5.0: sent.append(alerts) or True)
    db = _db(data)
    store.pages[url] = _page(120)
    db(lambda conn: conn.execute("UPDATE wishlist_links SET checked_at = '2000-01-01T00:00:00+00:00'"))
    price_watch.run_due(db, "notify.phone", fetcher=store, pause=0)
    assert [alert["kind"] for alert in http.get("/api/price-watch/alerts").json()] == ["price_up"]
    assert sent == []
    store.pages[url] = _page(90)
    db(lambda conn: conn.execute("UPDATE wishlist_links SET checked_at = '2000-01-01T00:00:00+00:00'"))
    price_watch.run_due(db, "notify.phone", fetcher=store, pause=0)
    assert [alert["kind"] for batch in sent for alert in batch] == ["price_drop"]
