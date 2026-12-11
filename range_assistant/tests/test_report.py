import io
from datetime import date

from PIL import Image
from pypdf import PdfReader

from app.db import connect, migrate
from app.photos import store_upload
from app.report import build_html, build_pdf
from app.repository import add_owner_photo, add_serial, create_firearm, create_location
from app.settings import Settings


def test_report_includes_serial_location_and_photo(tmp_path):
    data = tmp_path / "data"
    settings = Settings(
        data_dir=data,
        db_path=data / "range_assistant.db",
        files_dir=data / "files",
        thumbs_dir=data / "thumbs",
        backup_dir=data / "backups",
        mqtt_enabled=False,
        mqtt_host="",
        mqtt_port=1883,
        mqtt_username="",
        mqtt_password="",
        mqtt_discovery_prefix="homeassistant",
        expiration_warning_days=90,
    )
    settings.ensure_dirs()
    connection = connect(settings.db_path)
    migrate(connection, settings.backup_dir)
    place = create_location(connection, {"name": "Main safe"})
    gun = create_firearm(
        connection,
        {
            "make": "Glock",
            "model": "19",
            "serial": "SN-CANARY-99881",
            "location_id": place["id"],
            "current_value": 500,
        },
        "2024-01-01",
    )
    add_serial(connection, gun["id"], {"label": "Slide", "serial": "SLIDE-1"})
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), (255, 255, 255)).save(buffer, "PNG")
    stored = store_upload(settings, buffer.getvalue(), "serial", "image/png", "stamp.png")
    add_owner_photo(connection, "firearm", gun["id"], "serial", "stamp", stored)

    html = build_html(connection, settings.files_dir, date(2026, 12, 11))
    assert "SN-CANARY-99881" in html
    assert "SLIDE-1" in html
    assert "Main safe" in html
    assert "data:image/jpeg;base64," in html

    pdf = build_pdf(connection, settings.files_dir, date(2026, 12, 11))
    assert pdf.startswith(b"%PDF")
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "SN-CANARY-99881" in text
    assert "Main safe" in text
    assert "SLIDE-1" in text
    connection.close()
