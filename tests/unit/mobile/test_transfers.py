"""Unit tests for the per-device isolated resumable mobile transfer store."""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import pytest

from dodaios.mobile.transfers import (
    INCOMPLETE_TTL_S,
    MAX_CHUNK_BYTES,
    MAX_TRANSFER_BYTES,
    MAX_TRANSFERS_PER_DEVICE,
    MobileTransferStore,
    TransferError,
    sanitize_filename,
)

_DEV_A = "a1b2c3d4e5f60718"
_DEV_B = "deadbeefcafebabe"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_chunked_upload_resume_idempotent_retry_and_complete(tmp_path: Path) -> None:
    payload = b"hello world! " * 8000
    store = MobileTransferStore(tmp_path / "transfers")
    rec = store.create(_DEV_A, filename="notes.txt", total_bytes=len(payload), sha256=_sha(payload))
    assert rec.state == "uploading"
    assert rec.received_bytes == 0

    first = payload[:40_000]
    second = payload[40_000:]
    after_first = store.write_chunk(_DEV_A, rec.id, offset=0, data=first)
    assert after_first.received_bytes == len(first)

    # Simulate restart by creating a new store instance pointing at the same root.
    restarted = MobileTransferStore(tmp_path / "transfers")
    assert restarted.get(_DEV_A, rec.id).received_bytes == len(first)

    # Idempotent retry of the exact first chunk succeeds.
    retry = restarted.write_chunk(_DEV_A, rec.id, offset=0, data=first)
    assert retry.received_bytes == len(first)

    # Conflicting bytes at an already-received offset fail with expected_offset.
    with pytest.raises(TransferError) as conflict:
        restarted.write_chunk(_DEV_A, rec.id, offset=0, data=b"X" * len(first))
    assert conflict.value.status == 409
    assert conflict.value.expected_offset == len(first)

    # Out-of-order future offset fails with expected_offset.
    with pytest.raises(TransferError) as gap:
        restarted.write_chunk(_DEV_A, rec.id, offset=len(first) + 10, data=b"abc")
    assert gap.value.status == 409
    assert gap.value.expected_offset == len(first)

    after_second = restarted.write_chunk(_DEV_A, rec.id, offset=len(first), data=second)
    assert after_second.received_bytes == len(payload)

    done = restarted.complete(_DEV_A, rec.id)
    assert done.state == "complete"
    assert restarted.complete(_DEV_A, rec.id).state == "complete"  # idempotent

    meta, path = restarted.open_download(_DEV_A, rec.id)
    assert meta.filename == "notes.txt"
    assert path.read_bytes() == payload


def test_cross_device_isolation_and_path_traversal_sanitization(tmp_path: Path) -> None:
    data = b"secret bytes"
    store = MobileTransferStore(tmp_path / "transfers")
    rec = store.create(
        _DEV_A,
        filename=r"..\..\C:\Windows\System32\evil.pdf",
        total_bytes=len(data),
        sha256=_sha(data),
    )
    assert rec.filename == "evil.pdf"
    assert ".." not in rec.filename
    assert "/" not in rec.filename and "\\" not in rec.filename

    # Device B cannot read, write, complete, download, or list device A's transfer.
    assert store.list_for_device(_DEV_B) == []
    with pytest.raises(TransferError) as err:
        store.get(_DEV_B, rec.id)
    assert err.value.status == 404
    with pytest.raises(TransferError):
        store.write_chunk(_DEV_B, rec.id, offset=0, data=data)
    with pytest.raises(TransferError):
        store.complete(_DEV_B, rec.id)
    assert store.delete(_DEV_B, rec.id) is False


def test_checksum_mismatch_marks_failed_and_cleans_partial(tmp_path: Path) -> None:
    data = b"actual content"
    store = MobileTransferStore(tmp_path / "transfers")
    rec = store.create(_DEV_A, filename="bad.bin", total_bytes=len(data), sha256=_sha(b"other"))
    store.write_chunk(_DEV_A, rec.id, offset=0, data=data)
    with pytest.raises(TransferError) as err:
        store.complete(_DEV_A, rec.id)
    assert err.value.status == 422
    assert store.get(_DEV_A, rec.id).state == "failed"
    assert not (tmp_path / "transfers" / _DEV_A / f"{rec.id}.part").exists()


def test_size_chunk_quota_and_ttl_sweep(tmp_path: Path) -> None:
    store = MobileTransferStore(tmp_path / "transfers")
    with pytest.raises(TransferError) as too_big:
        store.create(
            _DEV_A,
            filename="huge.bin",
            total_bytes=MAX_TRANSFER_BYTES + 1,
            sha256=_sha(b"a"),
        )
    assert too_big.value.status == 413

    with pytest.raises(TransferError):
        sanitize_filename("../..")

    rec = store.create(_DEV_A, filename="small.bin", total_bytes=10, sha256=_sha(b"0" * 10))
    with pytest.raises(TransferError) as bad_chunk:
        store.write_chunk(_DEV_A, rec.id, offset=0, data=b"x" * (MAX_CHUNK_BYTES + 1))
    assert bad_chunk.value.status == 413

    # Simulate expiry of incomplete upload.
    old_meta = tmp_path / "transfers" / _DEV_A / f"{rec.id}.json"
    parsed = rec.model_copy(update={"updated_at": time.time() - INCOMPLETE_TTL_S - 60})
    old_meta.write_text(parsed.model_dump_json(), encoding="utf-8")
    assert store.list_for_device(_DEV_A) == []
    assert not old_meta.exists()

    # Enforce per-device transfer count cap.
    for i in range(MAX_TRANSFERS_PER_DEVICE):
        store.create(_DEV_A, filename=f"f{i}.txt", total_bytes=1, sha256=_sha(b"x"))
    with pytest.raises(TransferError) as cap:
        store.create(_DEV_A, filename="overflow.txt", total_bytes=1, sha256=_sha(b"x"))
    assert cap.value.status == 429


def test_recovers_truncated_partial_after_simulated_crash(tmp_path: Path) -> None:
    data = b"abcdefghij"
    store = MobileTransferStore(tmp_path / "transfers")
    rec = store.create(_DEV_A, filename="crash.bin", total_bytes=len(data), sha256=_sha(data))
    store.write_chunk(_DEV_A, rec.id, offset=0, data=data[:4])
    # Simulate an extra uncommitted tail written before metadata replacement.
    part = tmp_path / "transfers" / _DEV_A / f"{rec.id}.part"
    with part.open("ab") as fh:
        fh.write(b"GARBAGE")
        fh.flush()
        os.fsync(fh.fileno())
    store.write_chunk(_DEV_A, rec.id, offset=4, data=data[4:])
    assert store.complete(_DEV_A, rec.id).state == "complete"
    assert store.open_download(_DEV_A, rec.id)[1].read_bytes() == data
