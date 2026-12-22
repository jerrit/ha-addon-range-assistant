"""Restores copy photos from the zip one at a time and refuse a damaged one cleanly."""

import io
import zipfile

import pytest
from PIL import Image

from app.db import connect, migrate
from app.errors import BadInput
from app.exporting import export_zip, import_zip
from app.photos import store_upload
from app.repository import add_owner_photo, create_firearm
from app.settings import load_settings


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OPTIONS_PATH", raising=False)
    found = load_settings()
    found.ensure_dirs()
    conn = connect(found.db_path)
    migrate(conn, found.backup_dir)
    conn.close()
    return found


def _with_photo(settings) -> str:
    conn = connect(settings.db_path)
    gun = create_firearm(conn, {"make": "Test", "model": "One"}, "2024-01-01")
    buf = io.BytesIO()
    Image.new("RGB", (30, 30), (1, 2, 3)).save(buf, "PNG")
    stored = store_upload(settings, buf.getvalue(), "gallery", "image/png", "a.png")
    add_owner_photo(conn, "firearm", gun["id"], "gallery", "", stored)
    conn.close()
    return stored["filename"]


def test_restore_puts_every_photo_back(settings):
    name = _with_photo(settings)
    original = (settings.files_dir / name).read_bytes()
    backup = export_zip(settings)
    (settings.files_dir / name).unlink()
    assert import_zip(settings, backup)["firearms"] == 1
    assert (settings.files_dir / name).read_bytes() == original


def test_damaged_photo_is_refused_and_live_files_stay(settings, tmp_path):
    name = _with_photo(settings)
    original = (settings.files_dir / name).read_bytes()
    backup = export_zip(settings)
    raw = bytearray(backup.read_bytes())
    with zipfile.ZipFile(backup) as archive:
        info = archive.getinfo(f"files/{name}")
    raw[info.header_offset + 30 + len(info.filename.encode()) + len(info.extra) + 5] ^= 0xFF
    damaged = tmp_path / "damaged.zip"
    damaged.write_bytes(bytes(raw))
    with pytest.raises(BadInput):
        import_zip(settings, damaged)
    assert (settings.files_dir / name).read_bytes() == original
