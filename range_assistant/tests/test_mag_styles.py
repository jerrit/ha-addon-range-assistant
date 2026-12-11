import io
import json
import zipfile

from app.db import MIGRATIONS, connect, migrate
from app.mags import gun_profile, resolve


def test_auto_style_inference():
    g19 = gun_profile({"make": "Glock", "model": "19 Gen5", "firearm_type": "Pistol"}, [])
    assert g19["standard_capacity"] == 15 and g19["glock"]
    assert resolve(g19, 15)["style"] == "double_stack"
    ext = resolve(g19, 17)
    assert ext["style"] == "extended" and ext["baseplate"] == "plus" and ext["extra"] == 2 and ext["body_rounds"] == 15
    stick = resolve(g19, 33)
    assert stick["style"] == "extended" and stick["baseplate"] == "flush" and stick["body_rounds"] == 33
    shield = gun_profile({"make": "Smith & Wesson", "model": "M&P Shield Plus", "firearm_type": "Pistol"}, [])
    assert resolve(shield, 6)["style"] == "single_stack" and resolve(shield, 7)["slim"]
    ar = gun_profile({"make": "BCM", "model": "Recce-16", "firearm_type": "Rifle", "caliber": "5.56"}, [])
    assert resolve(ar, 30)["style"] == "rifle_ar" and resolve(ar, 60)["style"] == "drum"
    r22 = gun_profile({"make": "Ruger", "model": "10/22", "firearm_type": "Rifle", "caliber": ".22 LR"}, [])
    assert resolve(r22, 10)["style"] == "rifle_straight"
    assert resolve(gun_profile({"firearm_type": "Shotgun"}, []), 5)["style"] == "shotgun"
    assert resolve(gun_profile({"firearm_type": "Revolver"}, []), 6)["style"] == "revolver"
    unknown = gun_profile({"make": "Acme", "model": "X", "firearm_type": "Pistol"}, [{"capacity": 12}, {"capacity": 15}])
    assert unknown["standard_capacity"] == 12 and resolve(unknown, 15)["extended"]
    assert resolve(g19, 15, "drum")["style"] == "drum"
    assert resolve(shield, 7, "auto", "pinky")["baseplate"] == "pinky"


def test_mag_style_api_and_preview(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19", "firearm_type": "Pistol"}).json()
    mag = http.post(f"/api/firearms/{gun['id']}/magazines", json={"capacity": 17, "count": 2}).json()
    assert mag["style"] == "auto" and mag["render"]["style"] == "extended"
    assert http.post(f"/api/firearms/{gun['id']}/magazines", json={"capacity": 15, "style": "bogus"}).status_code == 400
    edited = http.patch(f"/api/magazines/{mag['id']}", json={"style": "double_stack", "baseplate": "flush"}).json()
    assert edited["style"] == "double_stack" and edited["render"]["baseplate"] == "flush"
    prev = http.get(f"/api/firearms/{gun['id']}/magazine-preview", params={"capacity": 33}).json()
    assert prev["style"] == "extended" and prev["capacity"] == 33
    assert http.get(f"/api/firearms/{gun['id']}/magazine-preview", params={"capacity": 15, "style": "x"}).status_code == 400
    detail = http.get(f"/api/firearms/{gun['id']}").json()
    assert detail["magazines"][0]["render"]["style"] == "double_stack"


def test_mag_style_export_roundtrip_and_old_zip(client):
    http, _ = client
    gun = http.post("/api/firearms", json={"make": "Glock", "model": "19"}).json()
    http.post(f"/api/firearms/{gun['id']}/magazines", json={"capacity": 15, "style": "single_stack", "baseplate": "pinky"})
    blob = http.get("/api/export").content
    data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
    assert (data["magazines"][0]["style"], data["magazines"][0]["baseplate"]) == ("single_stack", "pinky")
    assert http.post("/api/import", files={"file": ("b.zip", blob, "application/zip")}).status_code == 200
    assert http.get(f"/api/firearms/{gun['id']}").json()["magazines"][0]["baseplate"] == "pinky"
    data["magazines"] = [{k: v for k, v in row.items() if k not in ("style", "baseplate")} for row in data["magazines"]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"app": "range_assistant", "format": 1}))
        archive.writestr("data.json", json.dumps(data))
    res = http.post("/api/import", files={"file": ("old.zip", buf.getvalue(), "application/zip")})
    assert res.status_code == 200, res.text
    mags = http.get(f"/api/firearms/{gun['id']}").json()["magazines"]
    assert (mags[0]["style"], mags[0]["baseplate"]) == ("auto", "auto")


def test_v5_database_upgrades_to_v6_with_backup(tmp_path):
    backups = tmp_path / "backups"
    conn = connect(tmp_path / "t.db")
    migrate(conn, backups, migrations=[step for step in MIGRATIONS if step.version <= 5])
    conn.execute("INSERT INTO firearms (make, model, created_at, updated_at) VALUES ('Glock', '19', 'now', 'now')")
    conn.execute("INSERT INTO magazines (firearm_id, capacity, label, count, created_at, updated_at) VALUES (1, 15, '', 4, 'now', 'now')")
    conn.commit()
    assert migrate(conn, backups) == MIGRATIONS[-1].version
    assert list(backups.glob("pre-migrate-v5-*.db"))
    assert tuple(conn.execute("SELECT capacity, count, style, baseplate FROM magazines").fetchone()) == (15, 4, "auto", "auto")
    conn.close()


def test_tiles_are_fixed_size_in_css():
    from pathlib import Path
    css = (Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "app.css").read_text()
    tail = css[css.index("1.3.1: equal mag tiles"):]
    assert "grid-auto-rows: 156px" in tail and "grid-template-rows: 104px 22px" in tail
    assert ".mag-tag { position: absolute" in tail
    assert "grid-template-rows: 64px 20px" in tail
