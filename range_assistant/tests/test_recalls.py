import json
import urllib.error
from datetime import date

import pytest

from app import recalls
from app.db import connect, migrate
from app.recall_sources import SOURCES, Source
from app.repository import create_firearm, dashboard

RUGER = Source("ruger", "Ruger safety announcements", "https://ruger.example/safety/", ("ruger", "sturm ruger"))
AGG = Source("agg", "Aggregate", "https://agg.example/recalls", ())

RUGER_HTML = """
<html><head><title>Ruger Safety Information</title></head><body>
<nav><ul><li><a href="/lcp-ii">LCP II</a></li><li>Recall Center</li></ul></nav>
<h1>Recall and Safety Announcements</h1>
<ul>
 <li><a href="/notices/lcp-max">LCP® MAX Manual Safety Models Safety Bulletin</a> - June 2026</li>
 <li><a href="/notices/sr22">SR22® Pistol Safety Recall Notice</a> - slide stop pin</li>
 <li><a href="https://evil.example/x" onclick="x()">Ruger-57 Safety and Recall Notice</a></li>
 <li><a href="javascript:alert(1)">Mark IV™ 22/45™ Lite Voluntary Safety Recall</a></li>
</ul>
<h2>Our products</h2>
<ul><li>Ruger SR22 pistol is great fun at the range</li></ul>
<footer>SR22 LCP Mark IV recall footer text</footer>
</body></html>
"""

AGG_HTML = """
<table>
<tr><th>Date</th><th>Maker</th><th>Model</th><th>Type</th></tr>
<tr><td>10/30/2008</td><td>Ruger</td><td>LCP</td><td><a href="https://ruger.example/old-lcp">Recall</a></td></tr>
<tr><td>05/24/2023</td><td>Taurus</td><td>GX4</td><td><a href="https://t.example/gx4">Recall</a></td></tr>
<tr><td>05/24/2023</td><td>Springfield Armory</td><td>10</td><td>Recall</td></tr>
<tr><td>01/01/2020</td><td>Smith &amp; Wesson</td><td>M&amp;P Shield EZ</td><td>Recall notice</td></tr>
</table>
"""

NEXT_HTML = """
<html><head><title>Consumer Firearm Recalls</title></head><body><div id="__next"></div>
<script id="__NEXT_DATA__" type="application/json">%s</script></body></html>
""" % json.dumps(
    {"props": {"pageProps": {"recalls": [
        {"title": "M&P SHIELD EZ PISTOL RECALL NOTICE", "description": "<h2>M&amp;P SHIELD EZ PISTOL IMPORTANT SAFETY RECALL</h2><p>Hammers cracked on pistols made in 2020.</p>"},
        {"title": "SW1911 Recall", "description": "<p>Affected SW1911 pistols should stop using the grip safety recall.</p>"},
    ], "navigation": [{"title": "Shield Plus recall menu entry that should be ignored entirely"}]}}}
)


def gun(id_, make, model):
    return {"id": id_, "make": make, "model": model}


def titles(hits):
    return sorted(hit["title"] for hit in hits)


def test_tokens_normalize_marks_ampersands_and_digit_boundaries():
    assert recalls.tokens("Smith & Wesson® M&P™9 Shield") == ["smith", "wesson", "m", "p", "9", "shield"]
    assert recalls.tokens("S&W SW1911") == ["s", "w", "sw", "1911"]
    assert recalls.tokens("Café") == ["cafe"]


def test_maker_page_matches_full_model_only_and_ignores_menus_and_footer():
    hits = recalls.find_hits(RUGER_HTML, RUGER, [gun(1, "Ruger", "SR22"), gun(2, "Ruger", "LCP"), gun(3, "Ruger", "LCP MAX"), gun(4, "Ruger", "Mark IV 22/45"), gun(5, "Ruger", "Wrangler")])
    by_gun = {hit["firearm_id"]: hit for hit in hits}
    assert set(by_gun) == {1, 3, 4}  # plain "LCP" must not match "LCP MAX"; Wrangler is not named
    assert by_gun[1]["title"].startswith("SR22") and by_gun[1]["url"] == "https://ruger.example/notices/sr22"
    assert by_gun[3]["url"] == "https://ruger.example/notices/lcp-max"
    # Links that are not http(s) are never stored; the page itself is used instead.
    assert by_gun[4]["url"] == "https://ruger.example/safety/"
    assert all(hit["url"].startswith(("http://", "https://")) for hit in hits)
    assert not any("footer" in hit["snippet"].lower() for hit in hits)  # footers and menus are skipped


def test_maker_page_skips_other_makers_guns():
    hits = recalls.find_hits(RUGER_HTML, RUGER, [gun(1, "Glock", "SR22"), gun(2, "Smith & Wesson", "SR22")])
    assert hits == []


def test_variants_do_not_match_the_base_model():
    html = "<h2>Recall</h2><p>M&amp;P Shield Plus safety recall notice</p>"
    sw = Source("sw", "S&W", "https://sw.example/r", ("smith wesson", "smith and wesson", "s w", "sw"))
    assert recalls.find_hits(html, sw, [gun(1, "Smith & Wesson", "Shield")]) == []
    assert len(recalls.find_hits(html, sw, [gun(1, "Smith & Wesson", "M&P Shield Plus")])) == 1
    # Numbers between the words of a model are tolerated: "M&P9 Shield Plus".
    html = "<p>M&amp;P9 Shield Plus safety recall</p>"
    assert len(recalls.find_hits(html, sw, [gun(1, "S&W", "M&P Shield Plus")])) == 1


def test_numeric_models_need_the_make_in_the_text():
    sw = Source("sw", "S&W", "https://sw.example/r", ("smith wesson", "s w"))
    html = "<p>Recall for pistols made after 10 June</p><p>Smith &amp; Wesson Model 10 recall notice</p>"
    hits = recalls.find_hits(html, sw, [gun(1, "Smith & Wesson", "10")])
    assert len(hits) == 1 and "Model 10" in hits[0]["snippet"]
    assert recalls.find_hits("<p>Recall for pistols made after 10 June</p>", sw, [gun(1, "Smith & Wesson", "10")]) == []


def test_aggregate_needs_make_and_model_in_the_same_row():
    owned = [gun(1, "Ruger", "LCP"), gun(2, "Taurus", "G2C"), gun(3, "Springfield", "Hellcat"), gun(4, "Springfield Armory", "10"), gun(5, "S&W", "M&P Shield EZ"), gun(6, "Glock", "LCP")]
    hits = recalls.find_hits(AGG_HTML, AGG, owned)
    ids = {hit["firearm_id"] for hit in hits}
    assert ids == {1, 4, 5}  # Glock "LCP" is not Ruger's row; Taurus G2C is not listed
    ruger = next(hit for hit in hits if hit["firearm_id"] == 1)
    assert ruger["url"] == "https://ruger.example/old-lcp"
    assert "Ruger" in ruger["title"] and "|" not in ruger["title"]


def test_json_embedded_pages_are_read_and_navigation_ignored():
    sw = Source("sw", "S&W", "https://sw.example/safety/recalls", ("smith wesson", "s w", "sw"))
    hits = recalls.find_hits(NEXT_HTML, sw, [gun(1, "Smith & Wesson", "M&P Shield EZ"), gun(2, "Smith & Wesson", "SW1911"), gun(3, "Smith & Wesson", "Shield Plus")])
    assert {hit["firearm_id"] for hit in hits} == {1, 2}
    assert [hit["title"] for hit in hits if hit["firearm_id"] == 1] == ["M&P SHIELD EZ PISTOL RECALL NOTICE"]


def test_inertia_page_with_slugs_links_to_the_notice():
    page = {"props": {"navigation": {"main": [{"title": "Hellcat recall nav"}]}, "recalls": {"data": [{"title": "Prodigy 2026 Recall", "slug": "prodigy-2026-recall", "description": "Springfield Armory is voluntarily recalling affected Prodigy pistols to protect safety."}]}}}
    import html as html_lib

    html = '<div id="app" data-page="%s"></div>' % html_lib.escape(json.dumps(page), quote=True)
    src = Source("sp", "Springfield", "https://support.example/recalls", ("springfield armory", "springfield"))
    hits = recalls.find_hits(html, src, [gun(1, "Springfield Armory", "Prodigy"), gun(2, "Springfield Armory", "Hellcat")])
    assert len(hits) == 1 and hits[0]["url"] == "https://support.example/recalls/prodigy-2026-recall"
    assert hits[0]["title"] == "Prodigy 2026 Recall"


def test_single_notice_page_gives_one_hit_titled_by_the_page():
    html = "<html><head><title>GX4 Safety Notice - Taurus</title></head><body><h1>IMPORTANT SAFETY NOTICE</h1><p>Stop using your GX4 pistol.</p><p>GX4 owners call us.</p></body></html>"
    src = Source("gx4", "Taurus GX4", "https://taurus.example/gx4/", ("taurus",), single=True)
    hits = recalls.find_hits(html, src, [gun(1, "Taurus", "GX4 Carry")])  # GX4 Carry matches through its first word
    assert len(hits) == 1 and hits[0]["title"] == "GX4 Safety Notice - Taurus" and hits[0]["url"] == "https://taurus.example/gx4/"


def test_every_curated_source_is_a_real_https_url_with_unique_id():
    assert len({source.id for source in SOURCES}) == len(SOURCES)
    assert all(source.url.startswith("https://") for source in SOURCES)
    assert any(not source.makes for source in SOURCES)  # at least one aggregate page


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "t.db")
    migrate(conn, tmp_path / "backups")
    conn.close()

    def run(fn):
        c = connect(tmp_path / "t.db")
        try:
            return fn(c)
        finally:
            c.close()

    return run


def _pages(mapping):
    def fetch(url):
        value = mapping.get(url)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise RuntimeError("HTTP 404")
        return value

    return fetch


def test_run_check_stores_dedupes_survives_failures_and_records_status(db):
    gun_row = db(lambda c: create_firearm(c, {"make": "Ruger", "model": "SR22", "serial": "SN-SECRET-777"}, "2026-01-01"))
    sources = (RUGER, Source("down", "Down", "https://down.example/x"), Source("boom", "Boom", "https://boom.example/x", ("ruger",)))
    fetcher = _pages({RUGER.url: RUGER_HTML, "https://down.example/x": RuntimeError("HTTP 403"), "https://boom.example/x": ValueError("weird")})
    first = recalls.run_check(db, fetcher=fetcher, sources=sources)
    assert first["checked"] == 3 and first["failed"] == 2 and first["new"] == 1
    hits = db(lambda c: recalls.list_hits(c))
    assert len(hits) == 1 and hits[0]["firearm_id"] == gun_row["id"] and hits[0]["status"] == "new" and hits[0]["first_seen"]
    assert hits[0]["url"] == "https://ruger.example/notices/sr22" and hits[0]["source_name"] == "Ruger safety announcements"
    status = db(lambda c: recalls.status_summary(c))
    assert status["checked_at"]
    # The status lists the curated sources; ours were not in it, so check the stored per-source state.
    saved = db(recalls._get_status)
    assert saved["sources"]["down"] == {"ok": False, "error": "HTTP 403"} and saved["sources"]["ruger"]["ok"] is True
    # Second run: nothing new, and a dismissed hit stays dismissed.
    db(lambda c: recalls.set_hit_status(c, hits[0]["id"], "dismissed"))
    again = recalls.run_check(db, fetcher=fetcher, sources=sources)
    assert again["new"] == 0
    assert db(lambda c: recalls.list_hits(c))[0]["status"] == "dismissed"
    assert db(recalls.new_hits) == []


def test_run_check_never_raises_when_everything_fails(db):
    db(lambda c: create_firearm(c, {"make": "Ruger", "model": "SR22"}, "2026-01-01"))
    result = recalls.run_check(db, fetcher=_pages({}), sources=(RUGER, AGG))
    assert result["failed"] == 2 and result["new"] == 0
    assert recalls.wait_idle(1)


def test_sold_firearms_are_not_checked_or_shown(db):
    from app.repository import set_status

    gun_row = db(lambda c: create_firearm(c, {"make": "Ruger", "model": "SR22"}, "2026-01-01"))
    recalls.run_check(db, fetcher=_pages({RUGER.url: RUGER_HTML}), sources=(RUGER,))
    assert len(db(recalls.new_hits)) == 1
    db(lambda c: set_status(c, gun_row["id"], {"status": "sold", "changed_on": "2026-02-01"}, "2026-02-01"))
    assert db(recalls.new_hits) == []


def test_notification_has_no_serials_and_goes_to_the_named_service(db, monkeypatch):
    db(lambda c: create_firearm(c, {"make": "Ruger", "model": "SR22", "serial": "SN-SECRET-777", "notes": "NOTE-SECRET"}, "2026-01-01"))
    sent = []

    class Fake:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(request, timeout=0):
        sent.append((request.full_url, request.get_header("Authorization"), json.loads(request.data)))
        return Fake()

    monkeypatch.setenv("SUPERVISOR_TOKEN", "tok")
    monkeypatch.setattr(recalls.urllib.request, "urlopen", fake_urlopen)
    recalls.run_check(db, notify_service="notify.mobile_app_pixel", fetcher=_pages({RUGER.url: RUGER_HTML}), sources=(RUGER,))
    assert len(sent) == 1
    url, auth, payload = sent[0]
    assert url.endswith("/core/api/services/notify/mobile_app_pixel") and auth == "Bearer tok"
    blob = json.dumps(payload)
    assert "Ruger SR22" in blob and "SN-SECRET-777" not in blob and "NOTE-SECRET" not in blob
    assert db(lambda c: c.execute("SELECT notified FROM recall_hits").fetchone()[0]) == 1
    # No second notification for the same hit.
    recalls.run_check(db, notify_service="notify.mobile_app_pixel", fetcher=_pages({RUGER.url: RUGER_HTML}), sources=(RUGER,))
    assert len(sent) == 1


def test_notify_rejects_bad_service_names_and_failures_are_quiet(monkeypatch):
    hit = [{"firearm": "Ruger SR22", "title": "t", "source_name": "s", "url": "https://x.example"}]
    monkeypatch.setenv("SUPERVISOR_TOKEN", "tok")
    assert recalls.notify_ha("notify.../../evil", hit) is False
    assert recalls.notify_ha("", hit) is False
    monkeypatch.setattr(recalls.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    assert recalls.notify_ha("mobile_app_x", hit) is False


def test_fetch_reports_short_reasons_and_sends_a_short_user_agent(monkeypatch):
    seen = {}

    def boom(request, timeout=0):
        seen["ua"] = request.get_header("User-agent")
        seen["timeout"] = timeout
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(recalls.urllib.request, "urlopen", boom)
    with pytest.raises(RuntimeError, match="HTTP 403"):
        recalls.fetch_url("https://x.example/")
    assert seen["ua"].startswith("RangeAssistant/") and len(seen["ua"]) < 30 and 0 < seen["timeout"] <= 20

    monkeypatch.setattr(recalls.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(RuntimeError, match="timed out"):
        recalls.fetch_url("https://x.example/")


def test_api_check_now_actions_and_needs_attention(client, monkeypatch):
    http, _ = client
    gun_row = http.post("/api/firearms", json={"make": "Ruger", "model": "SR22", "serial": "SN-SECRET-777"}).json()
    other = http.post("/api/firearms", json={"make": "Glock", "model": "19"}).json()
    monkeypatch.setattr(recalls, "SOURCES", (RUGER,))
    monkeypatch.setattr(recalls, "fetch_url", _pages({RUGER.url: RUGER_HTML}))
    # start_check uses the module's default source list
    import app.recalls as module

    original = module.run_check

    def run_with_sources(db, notify_service="", fetcher=None, sources=(RUGER,), on_done=None):
        return original(db, notify_service, fetcher, (RUGER,), on_done)

    monkeypatch.setattr(module, "run_check", run_with_sources)
    first = http.get("/api/recalls").json()
    assert first["status"]["checked_at"] is None and first["hits"] == [] and len(first["status"]["sources"]) == 1
    assert http.post("/api/recalls/check").status_code == 202
    assert recalls.wait_idle(10)
    shown = http.get("/api/recalls").json()
    assert shown["status"]["checked_at"] and len(shown["hits"]) == 1
    hit = shown["hits"][0]
    assert hit["firearm_id"] == gun_row["id"] and "SN-SECRET-777" not in json.dumps(shown)
    home = http.get("/api/dashboard").json()
    item = [i for i in home["needs_attention"] if i["type"] == "recall"][0]
    assert item["id"] == hit["id"] and item["url"] == hit["url"] and item["title"] == "Possible recall: Ruger SR22" and home["recalls_new"] == 1
    assert other["id"] not in [i.get("firearm_id") for i in home["needs_attention"] if i["type"] == "recall"]
    assert http.post(f"/api/recalls/{hit['id']}/not-mine").json()["status"] == "not_mine"
    assert not [i for i in http.get("/api/dashboard").json()["needs_attention"] if i["type"] == "recall"]
    assert http.post(f"/api/recalls/{hit['id']}/restore").json()["status"] == "new"
    assert http.post(f"/api/recalls/{hit['id']}/dismiss").json()["status"] == "dismissed"
    assert http.post(f"/api/recalls/{hit['id']}/explode").status_code == 404
    assert http.post("/api/recalls/9999/dismiss").status_code == 404


def test_check_now_while_running_does_not_start_a_second_check(db):
    assert recalls._running.acquire(blocking=False)
    try:
        assert recalls.run_check(db, fetcher=_pages({}), sources=()) == {"skipped": "already running"}
    finally:
        recalls._running.release()
