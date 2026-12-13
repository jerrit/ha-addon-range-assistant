from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def test_addon_metadata_and_icons():
    config = (ROOT / "config.yaml").read_text(encoding="utf-8")
    assert 'version: "1.13.0"' in config
    assert "ingress: true" in config
    assert "mdi:target" in config
    assert "amd64" in config
    assert "aarch64" in config
    # Home Assistant downloads a ready-made image per architecture (see .github/workflows/publish.yml).
    assert 'image: "ghcr.io/jerrit/{arch}-addon-range_assistant"' in config
    assert not (ROOT / "build.yaml").exists()
    workflow = (ROOT.parent / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")
    assert "addon-range_assistant" in workflow and "aarch64" in workflow
    docs = (ROOT / "DOCS.md").read_text(encoding="utf-8")
    assert "/data" in docs
    assert "binary_sensor.ra_firearm_" in docs
    assert "serial number" in docs.lower()
    readme = (ROOT.parent / "README.md").read_text(encoding="utf-8")
    assert "Add-on store" in readme
    icon = Image.open(ROOT / "icon.png")
    logo = Image.open(ROOT / "logo.png")
    assert icon.size == (128, 128)
    assert logo.size == (250, 100)
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    for label in ("Home", "Firearms", "Range", "More"):
        assert label in html
    assert 'capture="environment"' in script
    assert "localStorage" in script


def test_ingress_base_and_shell(client):
    http, _data = client
    page = http.get("/")
    assert page.status_code == 200
    assert 'base href="/"' in page.text
    health = http.get("/api/health")
    assert health.status_code == 200
    from app.db import MIGRATIONS

    assert health.json()["schema"] == max(step.version for step in MIGRATIONS)
    ingress = http.get("/", headers={"X-Ingress-Path": "/api/hassio_ingress/abc"})
    assert 'base href="/api/hassio_ingress/abc/"' in ingress.text
    assert 'content="/api/hassio_ingress/abc"' in ingress.text
