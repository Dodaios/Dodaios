"""The 0600 JSON file that keeps credentials where no OS store works."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

# Serializes load-mutate-save across in-process writers; there is no
# cross-process lock.
_WRITE_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_CACHE: dict[Path, tuple[tuple[int, int], dict[str, str]]] = {}


#: How the system's own store is named to a person.
OS_STORE = "the system's credential store"

#: What the last deletion of a key left: whether the key is gone from everything Dodaios
#: reads, and the store that kept it or may hold a copy.
_LEFT: dict[str, tuple[bool, Path | str]] = {}

#: Files that could not be read or changed, and when that was last tried.
_REFUSED: dict[Path, float] = {}
_WAIT_S, _REMEMBER_S = 0.5, 5.0


def deletion_verified(key: str, gone: bool, kept_by: Path | str | None) -> bool:
    """Whether ``key`` is nowhere; else note ``kept_by``, the store that stood in the way."""
    before = _LEFT.pop(key, None)
    if kept_by:
        _LEFT[key] = (gone, kept_by)
        if _LEFT[key] != before:
            logging.getLogger(__name__).warning(
                "A key is deleted, but %s cannot be read or changed and may still hold a copy. "
                "Delete that file once you need nothing in it."
                if gone else "A key is not deleted: %s cannot be changed.", kept_by
            )
    return gone and not kept_by


def unreadable_copy(key: str) -> Path | None:
    """The file that alone kept the last ``delete_secret(key)`` from being verified.

    It cannot be read or not be changed. Nothing Dodaios reads has the key any more, so
    the caller names this file. ``None`` when the key may still be in use.
    """
    gone, kept_by = _LEFT.get(key, (False, None))
    return kept_by if gone and isinstance(kept_by, Path) else None


def kept_in(key: str) -> Path | str | None:
    """The store that kept ``key`` in use at the last ``delete_secret(key)``."""
    gone, kept_by = _LEFT.get(key, (True, None))
    return None if gone else kept_by


def why_not_deleted(key: str, default: str) -> str:
    """``default``, and the store that kept ``key``."""
    store = kept_in(key)
    if store is None:
        return default
    default = default.rstrip(".")
    return f"{default}. The key may still be in {store}, which cannot be changed right now."


def refused_file() -> Path | None:
    """The file that could not be read or changed in the last few seconds: ask it again."""
    now = time.monotonic()
    return next((f for f, tried in list(_REFUSED.items()) if now - tried < _REMEMBER_S), None)


def why_not_saved(default: str) -> str:
    """What to say when ``set_secret`` just failed: the file that was in the way, if one was."""
    file = refused_file()
    return default if file is None else (
        f"Nothing was saved: {file} cannot be read or changed right now, and was left as it is. "
        "Another program may be using it, so try again in a moment. If that does not help, the "
        "file or its folder belongs to another account, or the disk is full."
    )


def clear_cache() -> None:
    """Forget every parsed file, and which ones were refused."""
    _REFUSED.clear()
    with _CACHE_LOCK:
        _CACHE.clear()


class UnreadableCredentialFile(Exception):
    """The file is there, but damaged or another account's: it may hold any entry."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"{path} cannot be read")
        self.path = path


class CredentialFile:
    """Minimal credential store keyed by ``(service, username)``."""

    def __init__(self, where: Callable[[], Path]) -> None:
        self._path = where

    def _read_bytes(self) -> bytes:
        """The content. On Windows another program can hold the file for a moment: wait for it."""
        f = self._path()
        started = time.monotonic()
        wait = 0.0 if started - _REFUSED.get(f, -_REMEMBER_S) < _REMEMBER_S else _WAIT_S
        while True:
            try:
                return f.read_bytes()
            except PermissionError:
                if time.monotonic() - started >= wait or not os.access(f, os.R_OK):
                    _REFUSED[f] = time.monotonic()
                    raise
                time.sleep(0.05)

    def _read(self) -> dict[str, str]:
        """The stored entries; raises for a file that is there but cannot be read."""
        try:
            raw = self._read_bytes()
        except FileNotFoundError:  # nothing was ever stored
            return {}
        if not raw.strip(b"\0 \t\r\n"):  # what a power cut leaves: no key is in it
            return {}
        parsed = json.loads(raw)  # knows UTF-8, UTF-16 and UTF-32, with or without a mark
        if not isinstance(parsed, dict):
            raise ValueError("the credential store is not a JSON object")
        return parsed

    def _load(self) -> dict[str, str]:
        try:
            f = self._path()
            info = f.stat()
            fid = (info.st_mtime_ns, info.st_size)
            with _CACHE_LOCK:
                cached = _CACHE.get(f)
                if cached is not None and cached[0] == fid:
                    return cached[1]
            parsed = self._read()
            with _CACHE_LOCK:
                _CACHE[f] = (fid, parsed)
            return parsed
        except (OSError, ValueError):  # no file, or a corrupt one: it must never crash a read
            return {}

    def _save(self, data: dict[str, str], aside: Path | None = None) -> None:
        """Replace the file, which is moved to ``aside`` first when it is given."""
        f = self._path()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.tmp.{os.getpid()}")
        try:
            tmp.unlink(missing_ok=True)
            descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(data))
            if aside is not None:
                os.replace(f, aside)
                logging.getLogger(__name__).warning(
                    "The credential store is damaged. What it held is kept in %s.", aside
                )
            os.replace(tmp, f)
            with _CACHE_LOCK:
                _CACHE.pop(f, None)
        except OSError as exc:
            _REFUSED[f] = time.monotonic()
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"failed to write credential store {f}: {exc}") from exc

    @staticmethod
    def _k(service: str, username: str) -> str:
        return f"{service}\x00{username}"

    def get(self, service: str, username: str) -> str | None:
        return self._load().get(self._k(service, username))

    def set(self, service: str, username: str, password: str) -> None:
        """Store one entry; a file with damaged content is put aside, never overwritten.

        One that cannot be read may be whole: the save fails and leaves it alone.
        """
        with _WRITE_LOCK:
            aside = None
            try:
                data = dict(self._read())
            except ValueError:  # the new key must be saved all the same
                f, stamp = self._path(), int(time.time())
                while (aside := f.with_name(f"{f.name}.unreadable-{stamp}")).exists():
                    stamp += 1
                data = {}
            data[self._k(service, username)] = password
            self._save(data, aside)

    def delete(self, service: str, username: str) -> None:
        """Remove one entry; raises when the file cannot be read."""
        with _WRITE_LOCK:
            try:
                data = dict(self._read())
            except (PermissionError, ValueError) as exc:
                if isinstance(exc, PermissionError) and os.access(self._path(), os.R_OK):
                    raise  # held by another program: the entry is in use again after that
                raise UnreadableCredentialFile(self._path()) from exc
            if data.pop(self._k(service, username), None) is not None:
                self._save(data)

    def unreadable(self) -> Path | None:
        """The file, when :meth:`delete` would raise :class:`UnreadableCredentialFile`."""
        try:
            self._read()
        except (PermissionError, ValueError):  # the answer itself, named to the person
            return self._path()
        except OSError:  # says nothing about the file
            pass
        return None

    def kept_aside(self) -> list[Path]:
        """The files that :meth:`set` put aside."""
        f = self._path()
        return sorted(f.parent.glob(f"{f.name}.unreadable-*"))

    def usernames(self, service: str) -> tuple[str, ...]:
        """Every entry name stored under ``service`` (this store, unlike an OS one, can list)."""
        prefix = self._k(service, "")
        return tuple(name[len(prefix) :] for name in self._load() if name.startswith(prefix))


def delete_entry(
    stores: Sequence[CredentialFile], service: str, username: str
) -> tuple[bool, Path | None]:
    """Delete one entry from every file: ``(the app has none left, the file in the way)``.

    The app reads the first one alone, and has nothing from it when it cannot be read. Any
    other that cannot be read or changed holds at most a copy, so it is only named.
    """
    gone, in_the_way = True, None
    for store in stores:
        try:
            store.delete(service, username)
        except (UnreadableCredentialFile, OSError, RuntimeError) as exc:  # the caller logs it
            in_the_way = in_the_way or store._path()
            if store is stores[0] and not isinstance(exc, UnreadableCredentialFile):
                gone = False
    return gone and stores[0].get(service, username) is None, in_the_way


def leftover(stores: Sequence[CredentialFile], services: Iterable[str]) -> Path | None:
    """The first file that cannot be read, or that kept a copy of a deleted key.

    What the first store holds is in use, never a copy: it counts only while unreadable.
    """
    services, in_use = tuple(services), stores[0]._path()
    kept = [
        (key, kept_by) for key, (gone, kept_by) in list(_LEFT.items())
        if gone and kept_by != in_use
    ]
    for store in stores:
        file = store._path()
        if store.unreadable() or any(
            store.get(service, key) for key, kept_by in kept if kept_by == file
            for service in services
        ):
            return file
    return None
