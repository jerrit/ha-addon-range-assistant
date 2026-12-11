import io
import json
import zipfile
from pathlib import Path

from app.db import MIGRATIONS, connect, migrate
from app.guides import clean_url, suggest

from tests.test_notes import _jpeg

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js"


def _wish(http, **extra):
    payload = {"name": "Staccato P", "kind": "gun", "make": "Staccato", "model": "P", "caliber": "9mm", "target_price": 2200, "priority": "want"}
    payload.update(extra)
    response = http.post("/api/wishlist", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_v7_database_upgrades_to_v8_with_backup(tmp_path):
    backups = tmp_path / "backups"
    conn = connect(tmp_path / "t.db")
    migrate(conn, backups, migrations=[step for step in MIGRATIONS if step.version <= 7])
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('Glock', '19', 'now', 'now')")
    conn.commit()
    assert MIGRATIONS[-1].version >= 8
    assert migrate(conn, backups) == MIGRATIONS[-1].version
    assert list(backups.glob("pre-migrate-v7-*.db"))
    for table in ("wishlist", "wishlist_links", "firearm_guides"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM firearms").fetchone()[0] == 1
    conn.close()


def test_crud_priority_sort_and_type_filter(client):
    http, _ = client
    some = _wish(http, name="Someday optic", kind="optic", priority="someday", target_price=300)
    want = _wish(http, name="Wanted gun")
    must = _wish(http, name="Must ammo", kind="ammo", priority="must", caliber="9mm", target_price=None)
    listing = http.get("/api/wishlist").json()
    assert [item["name"] for item in listing["items"]] == ["Must ammo", "Wanted gun", "Someday optic"]
    assert [item["name"] for item in http.get("/api/wishlist?kind=optic").json()["items"]] == ["Someday optic"]
    assert http.get("/api/wishlist?kind=bogus").status_code == 400
    assert want["target_price"] == 2200 and want["seen_price"] is None
    patched = http.patch(f"/api/wishlist/{some['id']}", json={"priority": "must", "seen_price": "250.50"}).json()
    assert patched["priority"] == "must" and patched["seen_price"] == 250.5
    assert http.get("/api/wishlist").json()["items"][0]["name"] == "Must ammo"
    assert http.post("/api/wishlist", json={"name": "x", "kind": "boat"}).status_code == 400
    assert http.post("/api/wishlist", json={"name": "x", "priority": "urgent"}).status_code == 400
    assert http.post("/api/wishlist", json={"name": ""}).status_code == 400
    assert http.post("/api/wishlist", json={"name": "x", "target_price": -5}).status_code == 400
    assert http.delete(f"/api/wishlist/{must['id']}").status_code == 204
    assert http.get(f"/api/wishlist/{must['id']}").status_code == 404


def test_reorder_within_priority(client):
    http, _ = client
    first, second, third = (_wish(http, name=name) for name in ("A", "B", "C"))
    http.post(f"/api/wishlist/{third['id']}/move", json={"direction": "up"})
    assert [i["name"] for i in http.get("/api/wishlist").json()["items"]] == ["A", "C", "B"]
    http.post(f"/api/wishlist/{first['id']}/move", json={"direction": "down"})
    assert [i["name"] for i in http.get("/api/wishlist").json()["items"]] == ["C", "A", "B"]
    http.post(f"/api/wishlist/{second['id']}/move", json={"direction": "down"})
    assert [i["name"] for i in http.get("/api/wishlist").json()["items"]] == ["C", "A", "B"]
    assert http.post(f"/api/wishlist/{second['id']}/move", json={"direction": "sideways"}).status_code == 400


def test_links_are_validated_and_replaced(client):
    http, _ = client
    item = _wish(http, links=[{"title": "Shop", "url": "https://example.com/p"}, "www.example.org/x"])
    assert [link["url"] for link in item["links"]] == ["https://example.com/p", "https://www.example.org/x"]
    assert http.post("/api/wishlist", json={"name": "bad", "links": [{"url": "javascript:alert(1)"}]}).status_code == 400
    assert http.post("/api/wishlist", json={"name": "bad", "links": [{"url": "data:text/html,hi"}]}).status_code == 400
    assert http.post("/api/wishlist", json={"name": "bad", "links": [{"url": "file:///etc/passwd"}]}).status_code == 400
    updated = http.patch(f"/api/wishlist/{item['id']}", json={"links": []}).json()
    assert updated["links"] == []


def test_got_it_creates_prefilled_firearm_and_marks_acquired(client):
    http, _ = client
    item = _wish(http, seen_price=2099.99, notes="Gift from nobody")
    result = http.post(f"/api/wishlist/{item['id']}/got-it").json()
    created = result["created"]
    assert created["type"] == "firearm" and created["path"] == f"#/firearms/{created['id']}/edit"
    gun = http.get(f"/api/firearms/{created['id']}").json()
    assert (gun["make"], gun["model"], gun["caliber"]) == ("Staccato", "P", "9mm")
    assert gun["purchase_price"] == 2099.99 and gun["notes"] == "Gift from nobody" and gun["purchase_date"]
    assert result["wish"]["status"] == "acquired" and result["wish"]["acquired_id"] == created["id"]
    assert http.post(f"/api/wishlist/{item['id']}/got-it").status_code == 400
    assert http.get("/api/wishlist").json()["items"] == []
    hidden = http.get("/api/wishlist").json()
    assert hidden["acquired"] == [] and hidden["acquired_count"] == 1
    shown = http.get("/api/wishlist?acquired=1").json()
    assert [i["name"] for i in shown["acquired"]] == ["Staccato P"]


def test_got_it_accessory_and_ammo_and_reopen(client):
    http, _ = client
    optic = _wish(http, name="Holosun 507C", kind="optic", make="Holosun", model="507C", caliber="", target_price=250)
    out = http.post(f"/api/wishlist/{optic['id']}/got-it").json()["created"]
    assert out["type"] == "accessory" and out["path"] == f"#/more/accessories/{out['id']}/edit"
    accessory = http.get(f"/api/accessories/{out['id']}").json()
    assert accessory["kind"] == "Optic" and accessory["make"] == "Holosun" and accessory["model"] == "507C" and accessory["purchase_price"] == 250
    ammo = _wish(http, name="Federal 9mm bulk", kind="ammo", make="Federal", model="124gr FMJ", caliber="9mm", target_price=None)
    made = http.post(f"/api/wishlist/{ammo['id']}/got-it").json()["created"]
    assert made["type"] == "ammo" and made["path"] == f"#/more/ammo/{made['id']}/edit"
    line = http.get(f"/api/ammo/{made['id']}").json()
    assert (line["caliber"], line["brand"], line["load"]) == ("9mm", "Federal", "124gr FMJ")
    light = _wish(http, name="Streamlight TLR-1", kind="accessory", make="", model="", caliber="", target_price=130)
    light_id = http.post(f"/api/wishlist/{light['id']}/got-it").json()["created"]["id"]
    made_light = http.get(f"/api/accessories/{light_id}").json()
    assert made_light["model"] == "Streamlight TLR-1" and made_light["kind"] == "Other"
    back = http.post(f"/api/wishlist/{optic['id']}/reopen").json()
    assert back["status"] == "wanted" and back["acquired_id"] is None
    assert [i["name"] for i in http.get("/api/wishlist").json()["items"]] == ["Holosun 507C"]
    assert http.get(f"/api/accessories/{out['id']}").status_code == 200  # reopening never deletes what was created


def test_photo_upload_replace_and_delete(client):
    http, data = client
    item = _wish(http)
    first = http.post(f"/api/wishlist/{item['id']}/photo", files={"file": ("a.jpg", _jpeg(), "image/jpeg")})
    assert first.status_code == 201
    second = http.post(f"/api/wishlist/{item['id']}/photo", files={"file": ("b.jpg", _jpeg(), "image/jpeg")}).json()
    shown = http.get(f"/api/wishlist/{item['id']}").json()
    assert shown["photo"]["id"] == second["id"]
    assert http.get(f"/api/photos/{second['id']}/thumb").status_code == 200
    assert http.post("/api/wishlist/999/photo", files={"file": ("b.jpg", _jpeg(), "image/jpeg")}).status_code == 404
    http.delete(f"/api/wishlist/{item['id']}")
    assert http.get(f"/api/photos/{second['id']}/file").status_code == 404
    assert not [p for p in (data / "photos").glob("*") if p.is_file()] if (data / "photos").exists() else True


def test_export_restore_wishlist_guides_and_old_zip(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Ruger", "model": "LCP II"}).json()
    http.post(f"/api/firearms/{gun['id']}/guides", json={"title": "Manual", "url": "https://ruger.com/m.pdf"})
    item = _wish(http, links=[{"title": "Shop", "url": "https://example.com"}], seen_price=100)
    http.post(f"/api/wishlist/{item['id']}/photo", files={"file": ("a.jpg", _jpeg(), "image/jpeg")})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert len(data["wishlist"]) == 1 and len(data["wishlist_links"]) == 1 and len(data["firearm_guides"]) == 1
    assert any(row["owner_type"] == "wish" for row in data["photos"])
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    restored = http.get(f"/api/wishlist/{item['id']}").json()
    assert restored["links"][0]["url"] == "https://example.com" and restored["photo"] and restored["seen_price"] == 100
    assert http.get(f"/api/firearms/{gun['id']}").json()["guides"][0]["title"] == "Manual"
    # An older zip with none of the new tables still restores, and leaves them empty.
    for key in ("wishlist", "wishlist_links", "firearm_guides"):
        data.pop(key)
    data["photos"] = [row for row in data["photos"] if row["owner_type"] != "wish"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")}).status_code == 200
    assert http.get("/api/wishlist?acquired=1").json()["items"] == []
    assert http.get(f"/api/firearms/{gun['id']}").json()["guides"] == []


def test_import_rejects_unsafe_saved_links(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Ruger", "model": "LCP"}).json()
    http.post(f"/api/firearms/{gun['id']}/guides", json={"title": "ok", "url": "https://example.com"})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    data["firearm_guides"][0]["url"] = "javascript:alert(1)"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    assert http.post("/api/import", files={"file": ("bad.zip", buf.getvalue(), "application/zip")}).status_code == 400


def test_dashboard_has_count_but_no_wish_money(client):
    http, _ = client
    _wish(http, target_price=5000, seen_price=4000)
    home = http.get("/api/dashboard").json()
    assert home["wishlist_count"] == 1
    assert "wish" not in json.dumps({k: v for k, v in home.items() if k != "wishlist_count"}).lower()
    assert "5000" not in json.dumps(home) and "4000" not in json.dumps(home)


def test_wish_ui_is_reachable_masked_and_safe():
    text = JS.read_text(encoding="utf-8")
    assert 'data-href="#/more/wishlist"' in text
    assert "money(item.target_price)" in text and "money(item.seen_price)" in text  # masked by privacy mode
    assert "wishlist" not in text[text.index("async function renderHome"):text.index("async function renderFirearms")]
    assert 'data-action="wish-gotit"' in text and 'location.hash = result.created.path' in text


# --- cleaning guides ---------------------------------------------------------

def test_guide_crud_and_validation(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19"}).json()
    made = http.post(f"/api/firearms/{gun['id']}/guides", json={"title": "Strip", "url": "https://www.youtube.com/watch?v=abc"})
    assert made.status_code == 201
    guide = made.json()
    untitled = http.post(f"/api/firearms/{gun['id']}/guides", json={"url": "https://www.example.com/page"}).json()
    assert untitled["title"] == "example.com"
    for bad in ("javascript:alert(1)", "ftp://x.com/a", "not a url", "", "https://", "data:text/html,x"):
        assert http.post(f"/api/firearms/{gun['id']}/guides", json={"url": bad}).status_code == 400, bad
    assert http.post("/api/firearms/999/guides", json={"url": "https://a.com"}).status_code == 404
    edited = http.patch(f"/api/guides/{guide['id']}", json={"title": "Better", "url": "https://example.com/z.pdf"}).json()
    assert edited["title"] == "Better" and edited["url"].endswith("z.pdf")
    assert http.patch(f"/api/guides/{guide['id']}", json={"url": "javascript:1"}).status_code == 400
    listing = http.get(f"/api/firearms/{gun['id']}/guides").json()
    assert [g["title"] for g in listing["guides"]] == ["Better", "example.com"]
    assert [g["title"] for g in http.get(f"/api/firearms/{gun['id']}").json()["guides"]] == ["Better", "example.com"]
    assert http.delete(f"/api/guides/{guide['id']}").status_code == 204
    assert http.delete(f"/api/guides/{guide['id']}").status_code == 404
    http.delete(f"/api/firearms/{gun['id']}")
    assert http.get(f"/api/firearms/{gun['id']}/guides").status_code == 404


def test_clean_url_normalises():
    assert clean_url("example.com/a") == "https://example.com/a"
    assert clean_url(" http://example.com ") == "http://example.com"


def test_suggestions_match_the_owned_guns_and_hide_saved(client):
    expected = {
        ("Derya", "TM22-A-18"): "derya.us/content/manuals",
        ("Mossberg", "Maverick 88"): "maverick-88",
        ("Ruger", "LCP II"): "dl/44/",
        ("Ruger", "LCP"): "dl/43/",
        ("Smith & Wesson", "M&P Shield Plus"): "SHIELD_PLUS",
        ("Tisas", "1911 A1 Govt"): "tisas-m1911",
    }
    for (make, model), needle in expected.items():
        found = suggest(make, model)
        assert len(found) == 3 and any(needle in link["url"] for link in found), (make, model)
        assert sorted(link["kind"] for link in found) == ["manual", "video", "video"]
    assert suggest("Ruger", "LCP MAX") == [] and suggest("Glock", "19") == [] and suggest("", "") == []
    lcp2 = {link["url"] for link in suggest("Ruger", "LCP II")}
    assert not lcp2 & {link["url"] for link in suggest("Ruger", "LCP")}
    assert len(suggest("Ruger", "LCP II", {next(iter(lcp2))})) == 2


def test_gun_detail_returns_suggestions_until_saved(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Mossberg", "model": "Maverick 88"}).json()
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert len(detail["suggestions"]) == 3 and detail["guides"] == []
    pick = detail["suggestions"][0]
    http.post(f"/api/firearms/{gun['id']}/guides", json={"title": pick["title"], "url": pick["url"]})
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert len(detail["suggestions"]) == 2 and len(detail["guides"]) == 1


def test_external_links_are_safe_and_shown_while_cleaning():
    text = JS.read_text(encoding="utf-8")
    assert 'target="_blank" rel="noopener noreferrer"' in text
    assert "youtube.com/results?search_query=" in text and "field strip cleaning" in text
    assert "owner's manual pdf" in text
    assert "function safeHref" in text and "javascript" not in text.split("function safeHref")[1].split("function extLink")[0].lower()
    assert 'id="clean-guide"' in text and "paintGuide" in text
    assert "guide-nudge" in text and "guideSection(gun)" in text
    assert 'data-action="add-guide"' in text and 'actions["edit-guide"]' in text


def test_seeded_nothing(client):
    http, _ = client
    assert http.get("/api/wishlist?acquired=1").json() == {"items": [], "acquired": [], "open_count": 0, "acquired_count": 0}
