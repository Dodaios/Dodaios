"""Local review PNG storage shared by the review tool and coding chats."""

from __future__ import annotations

import hashlib
import io
import os
import re
from pathlib import Path

MAX_SIZE = 10 * 1024 * 1024


def preview_cache_root(repo: Path) -> Path:
    """Local review evidence and builds for one checkout."""
    key = hashlib.sha256(os.fsencode(repo.resolve())).hexdigest()[:12]
    return Path.home() / ".cache" / "dodaios" / key


def folder(root: Path, key: str) -> Path:
    if not re.fullmatch(r"[1-9][0-9]{0,9}-[0-9a-f]{40}", key):
        raise ValueError("invalid")
    return root / "screens" / key


def check_png(data: bytes) -> str:
    from PIL import Image

    if not data or len(data) > MAX_SIZE:
        raise ValueError("invalid")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            if image.width * image.height > 16000000 or getattr(image, "is_animated", False):
                raise ValueError("invalid")
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("invalid") from exc
    return hashlib.sha256(data).hexdigest()


def read(root: Path, key: str, digest: str) -> bytes:
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid")
    directory = folder(root, key)
    path = directory / (digest + ".png")
    if (
        path.resolve().parent != directory.resolve()
        or path.is_symlink()
        or path.stat().st_size > MAX_SIZE
    ):
        raise ValueError("invalid")
    data = path.read_bytes()
    if check_png(data) != digest:
        raise ValueError("invalid")
    return data
