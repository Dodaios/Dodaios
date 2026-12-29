"""Last CLI probe results on disk, so a restart shows the CLI list at once.

Only status fields are stored: installed, version, binary path, the auth state
word, the binary's stat signature and when it was probed. No probe output, no
error text, no account label and no secret ever reaches the file. A reader
trusts an entry only while the binary still has the stored signature.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

from dodaios.clis.spec import CliStatus

log = logging.getLogger(__name__)

SNAPSHOT_VERSION = 1
_AUTH_STATES = ("connected", "expired", "not_connected", "unknown")
#: A catalog pattern may catch any word of a command's output; only this is stored.
_VERSION = re.compile(r"v?\d[\w.+-]{0,40}")


def snapshot_path(data_dir: Path) -> Path:
    return data_dir / "cache" / "cli_probe_snapshot.json"


def _signature(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError as exc:
        log.debug("cli snapshot: stat unavailable for %s (%s)", path, exc)
        return None
    return int(st.st_size), int(st.st_mtime_ns)


def save(path: Path, statuses: dict[str, CliStatus]) -> None:
    """Write ``statuses`` atomically; an entry that carries an error is left out."""
    entries: dict[str, dict[str, object]] = {}
    now = time.time()
    for name, status in statuses.items():
        if status.error:
            continue
        entry: dict[str, object] = {
            "installed": bool(status.installed),
            "version": status.version if _VERSION.fullmatch(status.version or "") else None,
            "binary_path": status.binary_path,
            "auth_status": status.auth_status,
            "probed_at": now,
        }
        if status.installed and status.binary_path:
            sig = _signature(status.binary_path)
            if sig is None:
                continue
            entry["size"], entry["mtime_ns"] = sig
        entries[name] = entry
    payload = json.dumps({"version": SNAPSHOT_VERSION, "entries": entries})
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError as exc:
            log.debug("cli snapshot: temp file cleanup failed (%s)", exc)
        raise


def load(path: Path) -> dict[str, tuple[CliStatus, float]]:
    """Return ``{cli name: (status, probed_at)}`` for entries whose binary is unchanged."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw["entries"] if raw.get("version") == SNAPSHOT_VERSION else {}
        items = list(entries.items())
    except FileNotFoundError:  # first start: nothing was saved yet
        log.debug("cli snapshot: none yet")
        return {}
    except (OSError, ValueError, KeyError, AttributeError) as exc:
        log.warning("cli snapshot: unreadable, probing from scratch (%s)", exc)
        return {}
    result: dict[str, tuple[CliStatus, float]] = {}
    for name, entry in items:
        try:
            installed = bool(entry["installed"])
            binary_path = entry.get("binary_path")
            if installed:
                if not isinstance(binary_path, str) or _signature(binary_path) != (
                    entry["size"],
                    entry["mtime_ns"],
                ):
                    continue
            auth = entry.get("auth_status")
            version = entry.get("version")
            result[name] = (
                CliStatus(
                    installed=installed,
                    version=version if isinstance(version, str) else None,
                    binary_path=binary_path if isinstance(binary_path, str) else None,
                    auth_status=auth if auth in _AUTH_STATES else "unknown",
                ),
                float(entry["probed_at"]),
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            log.debug("cli snapshot: skipped malformed entry %s (%s)", name, exc)
            continue
    return result
