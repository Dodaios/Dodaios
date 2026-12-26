"""Small display copies of content-addressed chat pictures.

This module is imported lazily after the output route has resolved and
allowlisted the original. Full-size viewing and downloads always use that
original. No preview files are written into the archive.
"""

from __future__ import annotations

import io
import logging
import re
from functools import lru_cache
from pathlib import Path

from anyio import CapacityLimiter
from anyio.lowlevel import RunVar
from anyio.to_thread import run_sync

log = logging.getLogger(__name__)
# Reuse the web server's warmed workers and lifecycle. A burst of pictures
# may consume at most two workers, outside the desktop's default executor.
_limiter: RunVar[CapacityLimiter] = RunVar("chat_thumbnail_limiter")
_MAX_INPUT = 32 * 1024 * 1024
_MAX_PIXELS = 16_777_216
_MAX_RESULT = 256 * 1024
_SIDE = 512
_ARCHIVE = re.compile(r"chat-media-[a-f0-9]{24}")
_IMAGE = re.compile(r"media\.(?:png|jpe?g|webp)")
_RECOVERED = re.compile(r"\d{8}T\d{6}__generated-image__[a-f0-9]{16}")


async def thumbnail(slug: str, target: Path) -> tuple[bytes, str] | None:
    """Return a cacheable thumbnail or let the caller stream the original."""
    archived = _ARCHIVE.fullmatch(slug) and _IMAGE.fullmatch(target.name)
    recovered = _RECOVERED.fullmatch(slug) and target.name == "generated-image.png"
    if not (archived or recovered):
        return None
    limiter = _limiter.get(None)
    if limiter is None:
        limiter = CapacityLimiter(2)
        _limiter.set(limiter)
    return await run_sync(_read, target, limiter=limiter)


def _read(target: Path) -> tuple[bytes, str] | None:
    try:
        stat = target.stat()
    except OSError:
        log.debug("Chat image no longer accessible", exc_info=True)
        return None
    if stat.st_size > _MAX_INPUT:
        return None
    return _render(target, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=64)
def _render(target: Path, mtime_ns: int, size: int) -> tuple[bytes, str] | None:
    """Bound retained bytes to 16 MiB. The timestamp invalidates replaced files."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        log.debug("Chat image resizing unavailable", exc_info=True)
        return None
    try:
        with Image.open(target, formats=("JPEG", "PNG", "WEBP")) as image:
            if (
                max(image.size) <= _SIDE
                or image.width * image.height > _MAX_PIXELS
                or getattr(image, "is_animated", False)
            ):
                return None
            alpha = "A" in image.getbands() or "transparency" in image.info
            image.thumbnail((_SIDE, _SIDE), Image.Resampling.BILINEAR)
            small = ImageOps.exif_transpose(image).convert("RGBA" if alpha else "RGB")
            small.info.clear()
            data = io.BytesIO()
            if alpha:
                small.save(data, format="PNG", compress_level=2)
                mime = "image/png"
            else:
                small.save(data, format="JPEG", quality=84)
                mime = "image/jpeg"
        if data.tell() > min(_MAX_RESULT, size):
            return None
        return data.getvalue(), mime
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        log.debug("Chat thumbnail unavailable, serving original", exc_info=True)
        return None
