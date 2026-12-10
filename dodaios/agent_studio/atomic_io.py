"""Windows-safe atomic file persistence and SHA-256 upload staging helpers.

Writes bytes into a same-directory temporary file, flushes and ``fsync``s it,
explicitly closes the file descriptor before calling ``os.replace()``, and
retries ``PermissionError`` (WinError 5 / 32 from antivirus or search indexers)
with bounded jittered backoff.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import tempfile
import time
from pathlib import Path

from dodaios.core.path_safety import UnsafePathError, safe_child

log = logging.getLogger(__name__)

#: Default maximum attachment size staged into a session upload folder (25 MiB).
DEFAULT_MAX_UPLOAD_BYTES = 25 * 1024 * 1024

#: Windows sharing-violation / access-denied winerrors worth retrying transiently.
_RETRYABLE_WINERRORS = frozenset({5, 32})

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._\- ]+")


def sha256_bytes(data: bytes) -> str:
    """Return the lowercase hex SHA-256 digest of *data*."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, *, chunk_size: int = 65_536) -> str:
    """Return the lowercase hex SHA-256 digest of the file at *path*."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _is_retryable_permission_error(exc: PermissionError) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror is None:
        return True
    return int(winerror) in _RETRYABLE_WINERRORS


def atomic_write_bytes(
    path: Path,
    data: bytes,
    *,
    max_attempts: int = 6,
    base_delay_s: float = 0.02,
    sleep_fn: object | None = None,
) -> Path:
    """Atomically write *data* to *path* with Windows-safe close-before-replace retry.

    Always removes the temporary file in ``finally`` if replacement did not occur.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sleeper = sleep_fn if callable(sleep_fn) else time.sleep

    tmp_path: Path | None = None
    try:
        fd, raw_tmp = tempfile.mkstemp(
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
        )
        staged = Path(raw_tmp)
        tmp_path = staged
        # Explicit write -> flush -> fsync -> close BEFORE os.replace().
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())

        last_exc: PermissionError | None = None
        for attempt in range(max_attempts):
            try:
                os.replace(staged, target)
                tmp_path = None
                return target
            except PermissionError as exc:
                last_exc = exc
                if not _is_retryable_permission_error(exc) or attempt + 1 >= max_attempts:
                    raise
                jitter = (secrets.randbelow(1000) / 1000.0) * base_delay_s
                delay = base_delay_s * (2**attempt) + jitter
                log.debug(
                    "atomic_write_bytes: transient PermissionError replacing %s "
                    "(attempt %d/%d, winerror=%s); retrying in %.3fs",
                    target,
                    attempt + 1,
                    max_attempts,
                    getattr(exc, "winerror", None),
                    delay,
                )
                sleeper(delay)
        if last_exc is not None:  # pragma: no cover - defensive fallback
            raise last_exc
        return target
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError as exc:
                log.debug("atomic_write_bytes: failed to remove temp %s: %s", tmp_path, exc)


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> Path:
    """Atomically write UTF-8 text to *path*."""
    return atomic_write_bytes(path, text.encode(encoding))


def sanitize_upload_filename(filename: str) -> str:
    """Normalise an untrusted upload filename into a single safe path component.

    Rejects path-traversal attempts (``..`` or directory separators) explicitly
    rather than silently flattening them.
    """
    raw = (filename or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or ":" in raw:
        raise UnsafePathError(f"unsafe upload filename: {filename!r}")
    cleaned = _SAFE_SEGMENT_RE.sub("_", raw).lstrip(".")
    if not cleaned:
        raise UnsafePathError(f"empty upload filename after sanitization: {filename!r}")
    return cleaned[:200]


def stage_upload_bytes(
    uploads_dir: Path,
    filename: str,
    data: bytes,
    *,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> tuple[Path, str, int]:
    """Validate, hash, and atomically stage an uploaded file inside *uploads_dir*.

    Returns ``(staged_path, sha256_hex, size_bytes)``.
    """
    if len(data) > max_bytes:
        raise ValueError(
            f"Attachment exceeds maximum allowed size ({len(data)} > {max_bytes} bytes)."
        )
    safe_name = sanitize_upload_filename(filename)
    uploads_dir.mkdir(parents=True, exist_ok=True)
    target = safe_child(uploads_dir, safe_name)
    digest = sha256_bytes(data)
    atomic_write_bytes(target, data)
    return target, digest, len(data)


__all__ = [
    "DEFAULT_MAX_UPLOAD_BYTES",
    "atomic_write_bytes",
    "atomic_write_text",
    "sanitize_upload_filename",
    "sha256_bytes",
    "sha256_file",
    "stage_upload_bytes",
]
