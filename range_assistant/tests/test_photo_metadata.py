"""Photos are never stored with location data, whatever the format or the browser claims."""

import io
import struct

from PIL import Image

from app import photos
from app.photos import store_upload
from app.settings import load_settings

GPS = 0x8825
ORIENTATION = 0x0112


def _settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OPTIONS_PATH", raising=False)
    settings = load_settings()
    settings.ensure_dirs()
    return settings


def _exif() -> Image.Exif:
    exif = Image.Exif()
    exif[ORIENTATION] = 6
    exif[0x010F] = "CAMERA-CANARY"
    exif[GPS] = {1: "N", 2: (32.0, 47.0, 0.0), 3: "W", 4: (96.0, 48.0, 0.0)}
    return exif


def _jpeg_with_gps() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 10, 10)).save(buf, "JPEG", exif=_exif().tobytes())
    return buf.getvalue()


def _stored(settings, result) -> bytes:
    return (settings.files_dir / result["filename"]).read_bytes()


def _assert_clean(blob: bytes) -> None:
    assert b"CAMERA-CANARY" not in blob
    with Image.open(io.BytesIO(blob)) as image:
        assert GPS not in image.getexif()


def test_tiff_with_gps_is_stored_as_a_clean_jpeg(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), (10, 200, 10)).save(buf, "TIFF", exif=_exif().tobytes())
    result = store_upload(settings, buf.getvalue(), "gallery", "image/tiff", "scan.tif")
    assert result["filename"].endswith(".jpg")
    assert result["content_type"] == "image/jpeg"
    blob = _stored(settings, result)
    _assert_clean(blob)
    with Image.open(io.BytesIO(blob)) as image:
        assert image.format == "JPEG"
        assert image.size == (20, 40)  # turned upright before the orientation tag was dropped


def test_jpeg_the_segment_parser_cannot_read_is_reencoded(tmp_path, monkeypatch):
    """A stray byte between segments made the cleaner keep the original, GPS included."""
    settings = _settings(tmp_path, monkeypatch)
    raw = _jpeg_with_gps()
    first_segment_end = 4 + struct.unpack(">H", raw[4:6])[0]
    odd = raw[:first_segment_end] + b"\x00" + raw[first_segment_end:]
    with Image.open(io.BytesIO(odd)) as image:
        assert GPS in image.getexif()  # browsers and Pillow still read it, GPS and all
    result = store_upload(settings, odd, "serial", "image/jpeg", "odd.jpg")
    assert result["content_type"] == "image/jpeg"
    _assert_clean(_stored(settings, result))


def test_a_failed_clean_never_keeps_the_original(tmp_path, monkeypatch):
    """Stands in for a HEIC that couldn't be re-saved: the cleaner hands back the input."""
    settings = _settings(tmp_path, monkeypatch)
    monkeypatch.setattr(photos, "strip_metadata", lambda raw, fmt: raw)
    result = store_upload(settings, _jpeg_with_gps(), "gallery", "image/jpeg", "gps.jpg")
    _assert_clean(_stored(settings, result))


def test_normal_jpeg_is_still_cleaned_in_place(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    raw = _jpeg_with_gps()
    blob = _stored(settings, store_upload(settings, raw, "gallery", "image/jpeg", "gps.jpg"))
    _assert_clean(blob)
    with Image.open(io.BytesIO(blob)) as stored, Image.open(io.BytesIO(raw)) as original:
        assert stored.getexif().get(ORIENTATION) == 6
        assert stored.tobytes() == original.tobytes()  # pixels untouched


def test_stored_type_comes_from_the_file_not_the_browser(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(buf, "PNG")
    result = store_upload(settings, buf.getvalue(), "gallery", "image/svg+xml", "x.svg")
    assert result["content_type"] == "image/png"
    assert result["filename"].endswith(".png")
    receipt = store_upload(settings, buf.getvalue(), "receipt", "text/html", "r.html")
    assert receipt["content_type"] == "image/png"
