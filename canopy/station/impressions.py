"""Local prints from completed images. The world never uses these as scenery."""

from __future__ import annotations

import hashlib
import io
import math
import os
from pathlib import Path
import re
import stat
import struct
import tempfile
import warnings

from station.live_files import read_local

MAX_IMAGE = 24 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_EDGE = 3840
STOCK_PIXELS = 3840 * 2160
_MAX_STOCK = 12 + 4 * STOCK_PIXELS
SUFFIXES = {"png": "png", "jpg": "jpg", "jpeg": "jpg", "webp": "webp"}


class PrintError(ValueError):
    """Invalid or unsupported artwork."""


def _stock(raw: bytes, fmt: str):
    from PIL import Image, ImageOps, UnidentifiedImageError

    if (
        not isinstance(raw, bytes)
        or not 1 <= len(raw) <= MAX_IMAGE
        or fmt not in SUFFIXES.values()
    ):
        raise PrintError("Invalid image delivery")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as opened:
                if (
                    opened.format != {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}[fmt]
                    or getattr(opened, "is_animated", False)
                    or min(opened.size) < 2
                    or max(opened.size) > 16384
                    or opened.width * opened.height > MAX_PIXELS
                ):
                    raise PrintError("Unsupported image")
                # Preserve native 4K landscape and portrait pixels. Bound
                # square media by area as well as by its longest side.
                factor = min(
                    1.0,
                    MAX_EDGE / max(opened.size),
                    math.sqrt(STOCK_PIXELS / (opened.width * opened.height)),
                )
                if factor < 1:
                    bounds = tuple(max(1, int(v * factor)) for v in opened.size)
                    opened.thumbnail(bounds, Image.Resampling.LANCZOS, reducing_gap=3)
                frame = ImageOps.exif_transpose(opened)
                rgba = frame.convert("RGBA")
                # Composite transparency on the paper base. No source metadata
                # or profile strings are copied across the native bridge.
                clean = Image.new("RGBA", rgba.size, (249, 247, 241, 255))
                clean.alpha_composite(rgba)
                width, height = clean.size
                if min(width, height) < 1:
                    raise PrintError("Unusable image")
                return (
                    struct.pack("<4sII", b"CPI1", width, height)
                    + clean.tobytes("raw", "BGRA"),
                    width,
                    height,
                )
    except (
        OSError,
        SyntaxError,
        ValueError,
        TypeError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OverflowError,
        struct.error,
    ) as error:
        raise PrintError("Unsupported or damaged image") from error


def _directory(path):
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise PrintError("Invalid private directory")
    for folder in (*reversed(path.parents), path):
        info = folder.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise PrintError("Invalid private directory")


def _digest(data: bytes):
    return hashlib.sha256(data).hexdigest()[:24]


class Impressions:
    def __init__(self, base: Path):
        self.home = base / "Prints"

    def receive(self, raw, extension):
        fmt = SUFFIXES.get(extension.lower().removeprefix("."))
        if not fmt:
            raise PrintError("Unsupported type")
        packet, width, height = _stock(raw, fmt)
        uid = _digest(packet)
        _directory(self.home.parent)
        self.home.mkdir(mode=0o700, exist_ok=True)
        _directory(self.home)
        target = self.home / (uid + ".cpi")
        if not target.exists() and not target.is_symlink():
            with tempfile.NamedTemporaryFile(
                dir=self.home, prefix=".press-", delete=False
            ) as file:
                temp = Path(file.name)
                original = os.fstat(file.fileno())
                try:
                    file.write(packet)
                    file.flush()
                    os.fsync(file.fileno())
                except OSError:
                    file.close()
                    if os.path.samestat(original, temp.lstat()):
                        temp.unlink()
                    raise
            try:
                _directory(self.home)
                if not os.path.samestat(original, temp.lstat()):
                    raise PrintError("Invalid publication")
                if os.name == "nt":
                    temp.rename(target)
                else:
                    os.link(temp, target)
            finally:
                if temp.exists() and os.path.samestat(original, temp.lstat()):
                    temp.unlink()
        if not self.verified(uid):
            raise PrintError("Invalid print store")
        return {"id": uid, "format": fmt, "width": width, "height": height}

    def verified(self, uid):
        if not isinstance(uid, str) or not re.fullmatch("[a-f0-9]{24}", uid):
            return False
        packet = read_local(self.home, uid + ".cpi", _MAX_STOCK)
        if not packet or len(packet) < 16 or _digest(packet) != uid:
            return False
        magic, w, h = struct.unpack_from("<4sII", packet)
        return (
            magic == b"CPI1"
            and 1 <= w <= MAX_EDGE
            and 1 <= h <= MAX_EDGE
            and w * h <= STOCK_PIXELS
            and len(packet) == 12 + 4 * w * h
        )
