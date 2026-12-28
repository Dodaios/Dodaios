"""Crash-safe, per-device isolated resumable file transfer store for the phone companion.

Every transfer belongs to exactly one ``device_id``. Cross-device lookups
return 404 (never leaking existence). Files are stored under opaque server-chosen
IDs (``<root>/<device_id>/<transfer_id>.{json,part,bin}``) so client-supplied
filenames can never influence filesystem paths.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from dodaios.core.paths import user_data_dir

log = logging.getLogger(__name__)

MAX_TRANSFER_BYTES = 50 * 1024 * 1024  # 50 MiB
DEFAULT_CHUNK_BYTES = 512 * 1024  # 512 KiB
MIN_CHUNK_BYTES = 64 * 1024  # 64 KiB
MAX_CHUNK_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_TRANSFERS_PER_DEVICE = 20
MAX_DEVICE_STORAGE_BYTES = 200 * 1024 * 1024  # 200 MiB
INCOMPLETE_TTL_S = 24 * 3600.0
_MAX_FILENAME_LEN = 180
_HASH_READ_BYTES = 256 * 1024

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ID_RE = re.compile(r"^[0-9a-f]{16,32}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class TransferError(Exception):
    """Domain error mapped directly to an HTTP status and optional resume offset."""

    def __init__(
        self,
        message: str,
        status: int = 400,
        *,
        expected_offset: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.expected_offset = expected_offset


class TransferRecord(BaseModel):
    id: str
    device_id: str
    filename: str = Field(max_length=_MAX_FILENAME_LEN)
    mime_type: str = Field(default="application/octet-stream", max_length=120)
    total_bytes: int = Field(gt=0, le=MAX_TRANSFER_BYTES)
    received_bytes: int = Field(default=0, ge=0)
    chunk_size: int = Field(default=DEFAULT_CHUNK_BYTES, ge=MIN_CHUNK_BYTES, le=MAX_CHUNK_BYTES)
    sha256: str
    state: Literal["uploading", "complete", "failed"] = "uploading"
    created_at: float
    updated_at: float
    completed_at: float | None = None

    def public(self) -> dict[str, Any]:
        """Public metadata: never exposes filesystem paths."""
        return {
            "id": self.id,
            "filename": self.filename,
            "mime_type": self.mime_type,
            "total_bytes": self.total_bytes,
            "received_bytes": self.received_bytes,
            "chunk_size": self.chunk_size,
            "sha256": self.sha256,
            "state": self.state,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
        }


def sanitize_filename(raw: str) -> str:
    """Return a safe display/download basename, or raise :class:`TransferError`."""
    cleaned = _CTRL_RE.sub("", str(raw or "")).strip()
    cleaned = cleaned.replace("\\", "/")
    base = cleaned.rsplit("/", 1)[-1]
    base = _DRIVE_RE.sub("", base).strip(" .")
    if not base or base in {".", ".."}:
        raise TransferError("Filename is empty or invalid.", 422)
    base = base[:_MAX_FILENAME_LEN].strip(" .")
    if not base or base in {".", ".."}:
        raise TransferError("Filename is empty or invalid.", 422)
    return base


def _validate_id(value: str, label: str) -> str:
    cleaned = str(value or "").strip().lower()
    if not _ID_RE.fullmatch(cleaned):
        raise TransferError(f"Invalid {label}.", 404)
    return cleaned


def _validate_sha256(value: str) -> str:
    cleaned = str(value or "").strip().lower()
    if not _SHA256_RE.fullmatch(cleaned):
        raise TransferError("sha256 must be a 64-character lowercase hex digest.", 422)
    return cleaned


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_READ_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


class MobileTransferStore:
    """Per-device isolated storage for resumable uploads and completed downloads."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (user_data_dir() / "mobile" / "transfers")
        self._lock = threading.RLock()

    def _device_dir(self, device_id: str) -> Path:
        safe_id = _validate_id(device_id, "device id")
        return self.root / safe_id

    def _paths(self, device_id: str, transfer_id: str) -> tuple[Path, Path, Path]:
        base = self._device_dir(device_id)
        safe_tid = _validate_id(transfer_id, "transfer id")
        return (
            base / f"{safe_tid}.json",
            base / f"{safe_tid}.part",
            base / f"{safe_tid}.bin",
        )

    def _write_meta(self, meta_path: Path, record: TransferRecord) -> None:
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".tr-", dir=meta_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(record.model_dump_json(indent=2))
            os.replace(name, meta_path)
        except OSError:
            try:
                os.unlink(name)
            except OSError:
                # Temp file was already cleaned up or never persisted.
                pass
            raise

    def _read_meta(self, meta_path: Path) -> TransferRecord | None:
        if not meta_path.is_file():
            return None
        try:
            return TransferRecord.model_validate_json(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("mobile.transfers: unreadable metadata %s: %s", meta_path.name, exc)
            return None

    def _sweep_expired_locked(self, device_dir: Path, now: float) -> None:
        if not device_dir.is_dir():
            return
        for meta_path in list(device_dir.glob("*.json")):
            record = self._read_meta(meta_path)
            if record is None:
                continue
            if record.state == "uploading" and (now - record.updated_at) > INCOMPLETE_TTL_S:
                self._remove_files(device_dir, record.id)

    def _remove_files(self, device_dir: Path, transfer_id: str) -> bool:
        removed = False
        for suffix in (".json", ".part", ".bin"):
            target = device_dir / f"{transfer_id}{suffix}"
            if target.exists():
                try:
                    target.unlink()
                    removed = True
                except OSError as exc:
                    log.debug("mobile.transfers: failed to unlink %s: %s", target.name, exc)
        return removed

    def _list_locked(self, device_dir: Path, now: float) -> list[TransferRecord]:
        self._sweep_expired_locked(device_dir, now)
        if not device_dir.is_dir():
            return []
        records: list[TransferRecord] = []
        for meta_path in device_dir.glob("*.json"):
            record = self._read_meta(meta_path)
            if record is not None:
                records.append(record)
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records

    def create(
        self,
        device_id: str,
        *,
        filename: str,
        total_bytes: int,
        sha256: str,
        mime_type: str = "application/octet-stream",
        chunk_size: int = DEFAULT_CHUNK_BYTES,
    ) -> TransferRecord:
        safe_device = _validate_id(device_id, "device id")
        safe_name = sanitize_filename(filename)
        digest = _validate_sha256(sha256)
        size = int(total_bytes)
        if size <= 0 or size > MAX_TRANSFER_BYTES:
            raise TransferError(
                f"File size must be between 1 and {MAX_TRANSFER_BYTES} bytes.", 413
            )
        chunk = max(MIN_CHUNK_BYTES, min(MAX_CHUNK_BYTES, int(chunk_size or DEFAULT_CHUNK_BYTES)))
        safe_mime = _CTRL_RE.sub("", str(mime_type or "application/octet-stream")).strip()[:120]
        if not safe_mime:
            safe_mime = "application/octet-stream"

        now = time.time()
        with self._lock:
            device_dir = self._device_dir(safe_device)
            existing = self._list_locked(device_dir, now)
            if len(existing) >= MAX_TRANSFERS_PER_DEVICE:
                raise TransferError(
                    "Too many transfers for this device. Delete old files first.", 429
                )
            reserved = sum(
                r.total_bytes if r.state != "failed" else 0 for r in existing
            )
            if reserved + size > MAX_DEVICE_STORAGE_BYTES:
                raise TransferError("Device transfer quota exceeded.", 507)
            transfer_id = secrets.token_hex(12)
            record = TransferRecord(
                id=transfer_id,
                device_id=safe_device,
                filename=safe_name,
                mime_type=safe_mime,
                total_bytes=size,
                received_bytes=0,
                chunk_size=chunk,
                sha256=digest,
                state="uploading",
                created_at=now,
                updated_at=now,
            )
            meta_path, part_path, _bin_path = self._paths(safe_device, transfer_id)
            meta_path.parent.mkdir(parents=True, exist_ok=True)
            part_path.touch()
            self._write_meta(meta_path, record)
            return record

    def list_for_device(self, device_id: str) -> list[TransferRecord]:
        with self._lock:
            return self._list_locked(self._device_dir(device_id), time.time())

    def get(self, device_id: str, transfer_id: str) -> TransferRecord:
        with self._lock:
            meta_path, _part_path, _bin_path = self._paths(device_id, transfer_id)
            record = self._read_meta(meta_path)
            if record is None or record.device_id != device_id.strip().lower():
                raise TransferError("Transfer not found.", 404)
            return record

    def _matches_existing(self, path: Path, offset: int, data: bytes) -> bool:
        if not path.is_file():
            return False
        with path.open("rb") as handle:
            handle.seek(offset)
            return hmac.compare_digest(handle.read(len(data)), data)

    def write_chunk(
        self,
        device_id: str,
        transfer_id: str,
        *,
        offset: int,
        data: bytes,
    ) -> TransferRecord:
        if len(data) > MAX_CHUNK_BYTES:
            raise TransferError(f"Chunk exceeds {MAX_CHUNK_BYTES} bytes.", 413)
        if offset < 0:
            raise TransferError("Offset must be non-negative.", 422)
        with self._lock:
            meta_path, part_path, bin_path = self._paths(device_id, transfer_id)
            record = self._read_meta(meta_path)
            if record is None or record.device_id != device_id.strip().lower():
                raise TransferError("Transfer not found.", 404)
            if offset + len(data) > record.total_bytes:
                raise TransferError(
                    "Chunk exceeds declared file size.",
                    413,
                    expected_offset=record.received_bytes,
                )
            if record.state == "complete":
                if self._matches_existing(bin_path, offset, data):
                    return record
                raise TransferError(
                    "Transfer is already complete with different bytes.",
                    409,
                    expected_offset=record.total_bytes,
                )
            if record.state == "failed":
                raise TransferError("Transfer failed; start a new transfer.", 409)

            # Recover actual on-disk length in case of a crash before meta replace.
            actual_size = part_path.stat().st_size if part_path.is_file() else 0
            received = min(record.received_bytes, actual_size)
            if actual_size > received and part_path.is_file():
                with part_path.open("r+b") as handle:
                    handle.truncate(received)

            if offset < received:
                if offset + len(data) <= received and self._matches_existing(
                    part_path, offset, data
                ):
                    return record
                raise TransferError(
                    "Chunk content conflicts with previously received bytes.",
                    409,
                    expected_offset=received,
                )
            if offset != received:
                raise TransferError(
                    "Upload offset mismatch.",
                    409,
                    expected_offset=received,
                )
            if data:
                with part_path.open("ab") as handle:
                    handle.write(data)
                    handle.flush()
            record.received_bytes = received + len(data)
            record.updated_at = time.time()
            self._write_meta(meta_path, record)
            return record

    def complete(self, device_id: str, transfer_id: str) -> TransferRecord:
        with self._lock:
            meta_path, part_path, bin_path = self._paths(device_id, transfer_id)
            record = self._read_meta(meta_path)
            if record is None or record.device_id != device_id.strip().lower():
                raise TransferError("Transfer not found.", 404)
            if record.state == "complete":
                return record
            if record.state == "failed":
                raise TransferError("Transfer failed; start a new transfer.", 409)
            if record.received_bytes != record.total_bytes or not part_path.is_file():
                raise TransferError(
                    "Transfer is incomplete.",
                    409,
                    expected_offset=record.received_bytes,
                )
            actual_digest = _sha256_file(part_path)
            if not hmac.compare_digest(actual_digest, record.sha256):
                try:
                    part_path.unlink()
                except OSError:
                    # Already removed before checksum failure handling finished.
                    pass
                record.state = "failed"
                record.received_bytes = 0
                record.updated_at = time.time()
                self._write_meta(meta_path, record)
                raise TransferError("SHA-256 checksum mismatch.", 422)
            os.replace(part_path, bin_path)
            now = time.time()
            record.state = "complete"
            record.updated_at = now
            record.completed_at = now
            self._write_meta(meta_path, record)
            return record

    def open_download(self, device_id: str, transfer_id: str) -> tuple[TransferRecord, Path]:
        with self._lock:
            meta_path, _part_path, bin_path = self._paths(device_id, transfer_id)
            record = self._read_meta(meta_path)
            if record is None or record.device_id != device_id.strip().lower():
                raise TransferError("Transfer not found.", 404)
            if record.state != "complete" or not bin_path.is_file():
                raise TransferError(
                    "Transfer is not complete yet.",
                    409,
                    expected_offset=record.received_bytes,
                )
            return record, bin_path

    def delete(self, device_id: str, transfer_id: str) -> bool:
        with self._lock:
            safe_device = _validate_id(device_id, "device id")
            safe_tid = _validate_id(transfer_id, "transfer id")
            return self._remove_files(self._device_dir(safe_device), safe_tid)


_STORE: MobileTransferStore | None = None
_STORE_LOCK = threading.Lock()


def get_transfer_store() -> MobileTransferStore:
    """Process-wide transfer store singleton."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = MobileTransferStore()
        return _STORE


def set_transfer_store(store: MobileTransferStore | None) -> None:
    """Test hook: swap the process-wide transfer store."""
    global _STORE
    with _STORE_LOCK:
        _STORE = store


__all__ = [
    "DEFAULT_CHUNK_BYTES",
    "INCOMPLETE_TTL_S",
    "MAX_CHUNK_BYTES",
    "MAX_DEVICE_STORAGE_BYTES",
    "MAX_TRANSFERS_PER_DEVICE",
    "MAX_TRANSFER_BYTES",
    "MIN_CHUNK_BYTES",
    "MobileTransferStore",
    "TransferError",
    "TransferRecord",
    "get_transfer_store",
    "sanitize_filename",
    "set_transfer_store",
]
