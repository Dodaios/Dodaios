"""Preview and apply the same inverse operation to a turn or a previous operation."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
import tempfile
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from loguru import logger

from .change_history import History, ignored_paths, safe_path
from .turn_changes import MAX_BYTES, Change, ChangeError, edits, inverse, patch, validate
from .turn_checkpoints import _head_commit, workspace_busy, workspace_lock


@lru_cache(maxsize=1)
def _preview_key() -> bytes:
    return secrets.token_bytes(32)


def _seal(*values: Any) -> str:
    payload = json.dumps(values, sort_keys=True, ensure_ascii=False).encode()
    return hmac.new(_preview_key(), payload, hashlib.sha256).hexdigest()


def _read(book: History, change: Change) -> tuple[str | None, int]:
    path = safe_path(book.root, book.folder, change.path)
    try:
        info = path.stat()
        if info.st_size > MAX_BYTES:
            raise ChangeError("unsupported")
        with path.open("rb") as handle:
            text = validate(handle.read(MAX_BYTES + 1).decode("utf-8"))
        return text, stat.S_IMODE(info.st_mode)
    except FileNotFoundError:  # Absence is an input to preview and stale-file detection.
        return None, change.mode


def _check(book: History, item: Change) -> None:
    if _read(book, item) != (item.before, item.mode):
        raise ChangeError("stale")


def _write(book: History, item: Change) -> None:
    path = safe_path(book.root, book.folder, item.path)
    if item.after is None:
        _check(book, item)
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(item.after.encode())
            handle.close()
            temp.chmod(item.mode)
            _check(book, item)
            if item.before is None:
                # A concurrent creator wins. Never replace a file we saw missing.
                os.link(temp, path)
            else:
                os.replace(temp, path)
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


@dataclass
class Plan:
    state: str
    updates: list[Change]
    conflicts: list[dict[str, Any]]
    inputs: list[Change]

    def response(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "token": self.token(),
            "conflicts": self.conflicts,
            "files": [
                {
                    "path": item.path,
                    "patch": patch(item),
                    "created": item.before is None,
                    "deleted": item.after is None,
                }
                for item in self.updates
            ],
        }

    def token(self) -> str:
        if self.conflicts or not self.updates:
            return ""
        return _seal(self.state, [asdict(item) for item in self.updates])

    def apply(self, book: History, token: str) -> str:
        if not token or not hmac.compare_digest(token, self.token()):
            raise ChangeError("stale")
        with workspace_lock:
            if workspace_busy(book.root):
                raise ChangeError("busy")
            if ignored_paths(book.root, [item.path for item in self.inputs]):
                raise ChangeError("unsupported")
            for item in self.inputs:
                _check(book, item)
            written = []
            committed = False
            try:
                for item in self.updates:
                    _write(book, item)
                    written.append(item)
                action = book.save(written)
                committed = True
                return action
            finally:
                if not committed:
                    _rollback(book, written)


def _rollback(book: History, written: list[Change]) -> None:
    """Roll back only our own exact outputs. An external edit always wins."""
    failed = False
    for item in reversed(written):
        try:
            _write(book, Change(item.path, item.after, item.before, item.mode))
        except (OSError, ValueError):
            logger.exception("Could not roll back selective undo of {}", item.path)
            failed = True
    if failed:
        raise ChangeError("partial")


def plan(book: History, selected: list[str], decisions: dict[str, str], state: str) -> Plan:
    remaining = set(selected)
    if not remaining or len(remaining) != len(selected):
        raise ChangeError("invalid")
    inputs = []
    conflicts: list[dict[str, Any]] = []
    updates = []
    paths = set()
    for index, file in enumerate(book.changes):
        picked = [edit for edit in edits(file, index) if edit.key in remaining]
        if not picked:
            continue
        remaining.difference_update(edit.key for edit in picked)
        if file.path.casefold() in paths:
            raise ChangeError("invalid")
        paths.add(file.path.casefold())
        current, mode = _read(book, file)
        after = inverse(file, picked, current, decisions, conflicts)
        delta = Change(file.path, current, after, mode)
        inputs.append(delta)
        if after != current:
            updates.append(delta)
    if remaining or not decisions.keys() <= set(selected):
        raise ChangeError("invalid")
    stamp = _seal(
        book.commit,
        _head_commit(book.root),
        book.source,
        book.actions,
        sorted(selected),
        [(item.path, item.before, item.mode) for item in inputs],
    )
    if (decisions or state) and not hmac.compare_digest(stamp, state):
        raise ChangeError("stale")
    return Plan(stamp, updates, conflicts, inputs)
