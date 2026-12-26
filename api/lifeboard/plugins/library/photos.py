"""Photo files: what an upload may be, and where it is kept.

Files live in DATA_DIR/photos, flat, named <sha256 of the bytes>.<jpg|png|webp>. A file is never
changed once written, and never deleted (see docs/plugins/ani-colle.md, step 5): rows (also
deleted ones) may point at it, and a nightly backup copies the folder.

Only the standard library reads the image header; nothing here decodes pixels.
"""

import hashlib
import os
import re
import struct
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path

from lifeboard.core.settings import get_settings

MAX_BYTES = 8 * 1024 * 1024
MAX_SIDE = 10_000  # a camera is under 12000; the page sends at most about 1600
MAX_PIXELS = 50_000_000
MAX_PER_ITEM = 20

EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
FILE_NAME = re.compile(r"[0-9a-f]{64}\.(?:jpg|png|webp)")


class NotAnImage(ValueError):
    """The bytes are not a JPEG, PNG or WebP this server accepts; the message is safe to show."""


@dataclass(frozen=True)
class Sniffed:
    content_type: str
    width: int
    height: int


def _jpeg(data: bytes) -> tuple[int, int]:
    # SOF markers carry the size; C4 (DHT), C8 (JPG) and CC (DAC) share the range but do not.
    sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    size: tuple[int, int] | None = None
    pos, end = 2, len(data)
    while pos + 4 <= end:
        if data[pos] != 0xFF:
            raise NotAnImage("not a valid JPEG")
        marker = data[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker == 0xD9:
            break
        if 0xD0 <= marker <= 0xD7 or marker in (0x01, 0x00):
            pos += 2
            continue
        (length,) = struct.unpack_from(">H", data, pos + 2)
        if length < 2 or pos + 2 + length > end:
            raise NotAnImage("not a valid JPEG")
        if marker in sof:
            if length < 8:
                raise NotAnImage("not a valid JPEG")
            height, width = struct.unpack_from(">HH", data, pos + 5)
            size = (width, height)
        if marker == 0xDA:  # the scan: entropy-coded data up to the end marker
            if size is None or data.rfind(b"\xff\xd9") <= pos + 2 + length:
                raise NotAnImage("not a valid JPEG")
            return size
        pos += 2 + length
    raise NotAnImage("not a valid JPEG")


def _png(data: bytes) -> tuple[int, int]:
    pos, size, seen_idat = 8, None, False
    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        body_end = pos + 8 + length
        if body_end + 4 > len(data):
            break
        (crc,) = struct.unpack_from(">I", data, body_end)
        if zlib.crc32(data[pos + 4 : body_end]) != crc:
            raise NotAnImage("not a valid PNG")
        if size is None:
            if kind != b"IHDR" or length != 13:
                raise NotAnImage("not a valid PNG")
            size = struct.unpack_from(">II", data, pos + 8)
        elif kind == b"IDAT":
            seen_idat = True
        elif kind == b"IEND":
            if not seen_idat or body_end + 4 != len(data):
                raise NotAnImage("not a valid PNG")
            return size
        pos = body_end + 4
    raise NotAnImage("not a valid PNG")


def _webp(data: bytes) -> tuple[int, int]:
    (riff_size,) = struct.unpack_from("<I", data, 4)
    if riff_size + 8 > len(data) or riff_size < 12:
        raise NotAnImage("not a valid WebP")
    kind = data[12:16]
    (chunk_size,) = struct.unpack_from("<I", data, 16)
    if 20 + chunk_size > riff_size + 8:
        raise NotAnImage("not a valid WebP")
    if kind == b"VP8 ":
        if chunk_size < 10 or data[23:26] != b"\x9d\x01\x2a":
            raise NotAnImage("not a valid WebP")
        width, height = struct.unpack_from("<HH", data, 26)
        return width & 0x3FFF, height & 0x3FFF
    if kind == b"VP8L":
        if chunk_size < 5 or data[20] != 0x2F:
            raise NotAnImage("not a valid WebP")
        (bits,) = struct.unpack_from("<I", data, 21)
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if kind == b"VP8X":
        if chunk_size < 10:
            raise NotAnImage("not a valid WebP")
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return width, height
    raise NotAnImage("not a valid WebP")


def sniff(data: bytes) -> Sniffed:
    """What the bytes are, by their magic and header, never by a name or a declared type.
    Raises NotAnImage for anything but a well-formed JPEG, PNG or WebP of a sane size."""
    if not data:
        raise NotAnImage("the file is empty")
    try:
        if data.startswith(b"\xff\xd8\xff"):
            content_type, (width, height) = "image/jpeg", _jpeg(data)
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            content_type, (width, height) = "image/png", _png(data)
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            content_type, (width, height) = "image/webp", _webp(data)
        else:
            raise NotAnImage("only JPEG, PNG and WebP photos are accepted")
    except struct.error:
        raise NotAnImage("not a valid image") from None
    if not (1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE) or width * height > MAX_PIXELS:
        raise NotAnImage("the image is too large in pixels")
    return Sniffed(content_type, width, height)


def photos_dir() -> Path:
    return get_settings().data_dir / "photos"


def file_name(data: bytes, content_type: str) -> str:
    """The name these bytes are stored under."""
    return f"{hashlib.sha256(data).hexdigest()}.{EXTENSIONS[content_type]}"


def store(data: bytes, content_type: str) -> str:
    """Write the bytes under their hash and return the file name. Bytes already there are not
    written again. A temp name in the same folder, fsync, then rename: a reader or a backup
    sees the whole file or none."""
    name = file_name(data, content_type)
    folder = photos_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    if target.exists():
        return name
    temp = folder / f".{name}.{uuid.uuid4().hex}.tmp"
    try:
        with open(temp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return name


def path_of(file: str) -> Path | None:
    """The path of a stored file name, or None for anything that is not one (the name is read
    from the database, never from a request, but it is checked all the same)."""
    return photos_dir() / file if FILE_NAME.fullmatch(file) else None
