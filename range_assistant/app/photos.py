"""Photo and document files under /data/files.

Photos have location and camera metadata removed when they are saved (see
app.metadata). The pixels are not re-encoded except for HEIC, for formats we
don't keep (TIFF, BMP and so on), and for any photo whose cleaning left
metadata behind: those become a fresh JPEG. PDFs are kept byte-for-byte.
"""

from __future__ import annotations

import io
import logging
import os
import re
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from app.errors import BadInput
from app.metadata import strip_metadata
from app.settings import Settings

log = logging.getLogger(__name__)

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:
    pillow_heif = None

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
SAFE_FILENAME = re.compile(r"^[0-9a-f]{32}\.(jpg|jpeg|png|webp|gif|heic|heif|pdf)$")

IMAGE_KINDS = {"gallery", "serial", "target", "front", "back", "note"}
ANY_FILE_KINDS = {"receipt", "document"}
SINGLETON_KINDS = {("wish", "gallery"), ("firearm", "serial"), ("serial", "serial"), ("license", "front"), ("license", "back")}

OWNER_KINDS = {
    "firearm": {"gallery", "serial", "receipt", "document"},
    "serial": {"serial"},
    "range_day": {"target"},
    "license": {"front", "back"},
    "note": {"note"},
    "wish": {"gallery"},
}

# Formats kept as uploaded (minus metadata): extension and the type the file is served as.
# The type comes from the bytes, never from what the browser said the file was.
_FORMATS = {
    "JPEG": (".jpg", "image/jpeg"),
    "MPO": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
    "WEBP": (".webp", "image/webp"),
    "GIF": (".gif", "image/gif"),
    "HEIF": (".heic", "image/heic"),
}
_ORIENTATION = 0x0112


def kinds_for(owner_type: str) -> set[str]:
    try:
        return OWNER_KINDS[owner_type]
    except KeyError as exc:
        raise BadInput("Unknown photo owner") from exc


def is_singleton(owner_type: str, kind: str) -> bool:
    return (owner_type, kind) in SINGLETON_KINDS


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def open_image(raw: bytes) -> Image.Image | None:
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
        return image
    except Exception:
        return None


def original_name(name: str | None) -> str:
    cleaned = Path(name or "upload").name.replace("\x00", "")[:180]
    return cleaned or "upload"


def leftover_metadata(raw: bytes) -> bool:
    """True when a cleaned photo still has EXIF beyond its orientation, or XMP, or can't be read."""
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if set(image.getexif()) - {_ORIENTATION}:
                return True
            return bool(image.info.get("xmp") or image.info.get("XML:com.adobe.xmp"))
    except Exception:
        return True


def reencode_jpeg(image: Image.Image) -> bytes:
    """A fresh JPEG of the pixels with no metadata at all, turned the right way up."""
    upright = ImageOps.exif_transpose(image)
    if upright.mode != "RGB":
        upright = upright.convert("RGB")
    upright.info.clear()
    buf = io.BytesIO()
    upright.save(buf, "JPEG", quality=92, exif=b"")
    return buf.getvalue()


def clean_image(raw: bytes, image: Image.Image) -> tuple[bytes, str, str]:
    """(bytes, extension, media type) with location and camera metadata gone.

    Known formats are cleaned in place. When that leaves metadata behind (a file the
    segment parser doesn't understand, or a HEIC that couldn't be re-saved), or the
    format is one we don't keep (TIFF, BMP and so on), the photo is re-encoded as a
    JPEG instead, so the original is never stored with its GPS data.
    """
    fmt = (image.format or "").upper()
    known = _FORMATS.get(fmt)
    if known is not None:
        cleaned = strip_metadata(raw, fmt)
        if not leftover_metadata(cleaned):
            return cleaned, known[0], known[1]
        log.warning("Metadata was left in a %s photo after cleaning; storing a re-encoded JPEG", fmt)
    try:
        return reencode_jpeg(image), ".jpg", "image/jpeg"
    except Exception as exc:
        raise BadInput("Couldn't remove location data from that photo. Try JPEG or PNG.") from exc


def store_upload(settings: Settings, raw: bytes, kind: str, content_type: str | None, upload_name: str | None) -> dict:
    # content_type is the browser's claim and is not used: the stored type comes from the bytes.
    if kind not in IMAGE_KINDS | ANY_FILE_KINDS:
        raise BadInput("Unknown attachment kind")
    if not raw:
        raise BadInput("That file is empty")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise BadInput("Files need to be 25 MB or smaller")

    image = open_image(raw)
    is_pdf = raw.startswith(b"%PDF")
    if kind in IMAGE_KINDS:
        if image is None:
            raise BadInput("Couldn't read that photo. Try JPEG or PNG.")
        raw, ext, media = clean_image(raw, image)
    elif is_pdf:
        ext = ".pdf"
        media = "application/pdf"
    elif image is not None:
        raw, ext, media = clean_image(raw, image)
    else:
        raise BadInput("Attach a photo or a PDF")

    filename = uuid.uuid4().hex + ext
    if not SAFE_FILENAME.match(filename):
        raise BadInput("Could not store that file")
    _write(settings.files_dir / filename, raw)
    if image is not None:
        _write_thumb(settings, image, filename)
    return {
        "filename": filename,
        "content_type": media,
        "original_name": original_name(upload_name),
    }


def _write_thumb(settings: Settings, image: Image.Image, filename: str) -> None:
    try:
        thumb = ImageOps.exif_transpose(image)
        if thumb.mode not in ("RGB", "L"):
            thumb = thumb.convert("RGB")
        thumb.thumbnail((960, 960))
        dest = settings.thumbs_dir / f"{Path(filename).stem}.jpg"
        buf = io.BytesIO()
        thumb.save(buf, "JPEG", quality=80)
        _write(dest, buf.getvalue())
    except Exception:
        return


def unlink_stored(settings: Settings, filename: str) -> None:
    if not SAFE_FILENAME.match(filename or ""):
        return
    files_root = settings.files_dir.resolve()
    thumbs_root = settings.thumbs_dir.resolve()
    file_path = (settings.files_dir / filename).resolve()
    thumb_path = (settings.thumbs_dir / f"{Path(filename).stem}.jpg").resolve()
    if file_path.is_file() and file_path.is_relative_to(files_root):
        file_path.unlink()
    if thumb_path.is_file() and thumb_path.is_relative_to(thumbs_root):
        thumb_path.unlink()


def resolve_stored(settings: Settings, filename: str) -> Path:
    if not SAFE_FILENAME.match(filename or ""):
        raise BadInput("Unknown file")
    path = (settings.files_dir / filename).resolve()
    if not path.is_file() or not path.is_relative_to(settings.files_dir.resolve()):
        raise BadInput("Photo file is missing")
    return path


def thumb_or_original(settings: Settings, filename: str) -> tuple[Path, str]:
    stem = Path(filename).stem
    thumb = (settings.thumbs_dir / f"{stem}.jpg").resolve()
    if thumb.is_file() and thumb.is_relative_to(settings.thumbs_dir.resolve()):
        return thumb, "image/jpeg"
    return resolve_stored(settings, filename), "application/octet-stream"


def jpeg_for_report(path: Path, max_edge: int = 1400) -> bytes | None:
    """A JPEG rendition for the printable report. The zip keeps the original."""
    try:
        image = Image.open(path)
        image = ImageOps.exif_transpose(image)
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.thumbnail((max_edge, max_edge))
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=82)
        return buf.getvalue()
    except Exception:
        return None
