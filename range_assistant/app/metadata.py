"""Remove location and camera metadata from photos without re-encoding them.

JPEG, PNG, and WebP are rewritten segment by segment, so the pixels stay
byte-for-byte the same. JPEG keeps only its orientation tag so photos still
display the right way up. HEIC/HEIF cannot be edited that way, so it is
re-encoded at high quality with no metadata. Anything else (GIF, PDF) is
left alone. When a file has nothing to remove, the original bytes come back
unchanged.
"""

from __future__ import annotations

import io
import logging
import struct

from PIL import Image

log = logging.getLogger(__name__)

_ORIENTATION = 0x0112
_GPS_IFD = 0x8825


def _jpeg_orientation(raw: bytes) -> int | None:
    try:
        with Image.open(io.BytesIO(raw)) as image:
            value = image.getexif().get(_ORIENTATION)
    except Exception:
        return None
    if isinstance(value, int) and 2 <= value <= 8:
        return value
    return None


def _segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def strip_jpeg(raw: bytes) -> bytes:
    if raw[:2] != b"\xff\xd8":
        return raw
    out = [b"\xff\xd8"]
    changed = False
    exif_written = False
    orientation = _jpeg_orientation(raw)
    i = 2
    n = len(raw)
    try:
        while i < n:
            if raw[i] != 0xFF:
                return raw  # Not a structure we understand; keep the original.
            while i + 1 < n and raw[i + 1] == 0xFF:
                i += 1
            marker = raw[i + 1]
            i += 2
            if marker == 0xD9:
                out.append(b"\xff\xd9")
                if raw[i:].strip(b"\x00"):
                    changed = True  # Trailing data (MPF previews, maker blobs) is dropped.
                break
            if 0xD0 <= marker <= 0xD7 or marker == 0x01:
                out.append(bytes([0xFF, marker]))
                continue
            length = struct.unpack(">H", raw[i : i + 2])[0]
            if length < 2 or i + length > n:
                return raw
            payload = raw[i + 2 : i + length]
            end = i + length
            if marker == 0xDA:
                out.append(_segment(marker, payload))
                j = end
                while j < n - 1:
                    if raw[j] == 0xFF and raw[j + 1] != 0x00 and not (0xD0 <= raw[j + 1] <= 0xD7):
                        break
                    j += 1
                out.append(raw[end:j])
                i = j
                continue
            keep = True
            if marker == 0xE1:
                keep = False
                changed = True
                if payload.startswith(b"Exif\x00\x00") and orientation and not exif_written:
                    exif = Image.Exif()
                    exif[_ORIENTATION] = orientation
                    out.append(_segment(0xE1, exif.tobytes()))
                    exif_written = True
            elif marker == 0xE2 and payload.startswith(b"MPF\x00"):
                keep = False
                changed = True
            elif marker in (0xED, 0xFE) or (0xE3 <= marker <= 0xEF and marker != 0xEE):
                keep = False
                changed = True
            if keep:
                out.append(raw[i - 2 : end])
            i = end
    except (IndexError, struct.error):
        return raw
    if not changed:
        return raw
    return b"".join(out)


_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_DROP = {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"}


def strip_png(raw: bytes) -> bytes:
    if not raw.startswith(_PNG_SIG):
        return raw
    out = [_PNG_SIG]
    changed = False
    i = len(_PNG_SIG)
    n = len(raw)
    while i + 8 <= n:
        length = struct.unpack(">I", raw[i : i + 4])[0]
        kind = raw[i + 4 : i + 8]
        end = i + 12 + length
        if end > n:
            return raw
        if kind in _PNG_DROP:
            changed = True
        else:
            out.append(raw[i:end])
        i = end
        if kind == b"IEND":
            if raw[i:].strip(b"\x00"):
                changed = True
            break
    if not changed:
        return raw
    return b"".join(out)


def strip_webp(raw: bytes) -> bytes:
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
        return raw
    chunks = []
    changed = False
    i = 12
    n = len(raw)
    while i + 8 <= n:
        kind = raw[i : i + 4]
        size = struct.unpack("<I", raw[i + 4 : i + 8])[0]
        end = i + 8 + size + (size & 1)
        if i + 8 + size > n:
            return raw
        if kind in (b"EXIF", b"XMP "):
            changed = True
        else:
            chunks.append(bytearray(raw[i : min(end, n)]))
        i = end
    if not changed:
        return raw
    for chunk in chunks:
        if bytes(chunk[:4]) == b"VP8X" and len(chunk) > 8:
            chunk[8] &= ~(0x08 | 0x04) & 0xFF
    body = b"WEBP" + b"".join(bytes(chunk) for chunk in chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def strip_heif(raw: bytes) -> bytes:
    try:
        import pillow_heif  # noqa: F401
    except Exception:
        return raw
    try:
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            if not image.info.get("exif") and not image.info.get("xmp"):
                return raw
            clean = image.copy()
        clean.info.pop("exif", None)
        clean.info.pop("xmp", None)
        buf = io.BytesIO()
        clean.save(buf, format="HEIF", quality=92)
        return buf.getvalue()
    except Exception:
        log.warning("Could not remove metadata from a HEIC photo; it was kept as-is")
        return raw


def strip_metadata(raw: bytes, image_format: str | None) -> bytes:
    """Return the photo without location/camera metadata, or `raw` when nothing changed."""
    fmt = (image_format or "").upper()
    try:
        if fmt in ("JPEG", "MPO"):
            return strip_jpeg(raw)
        if fmt == "PNG":
            return strip_png(raw)
        if fmt == "WEBP":
            return strip_webp(raw)
        if fmt in ("HEIF", "HEIC", "AVIF"):
            return strip_heif(raw)
    except Exception:
        log.warning("Metadata removal failed for a %s file; it was kept as-is", fmt)
    return raw


def has_location(raw: bytes) -> bool:
    """True when the photo carries GPS tags."""
    try:
        with Image.open(io.BytesIO(raw)) as image:
            exif = image.getexif()
            if _GPS_IFD in exif:
                return True
            xmp = image.info.get("xmp") or image.info.get("XML:com.adobe.xmp") or b""
            if isinstance(xmp, str):
                xmp = xmp.encode("utf-8", "ignore")
            return b"GPSLatitude" in xmp or b"exif:GPS" in xmp
    except Exception:
        return False
