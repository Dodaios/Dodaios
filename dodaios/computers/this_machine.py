"""Whether an SSH server is the computer the app itself runs on.

An address can lead back here: this PC's own LAN address, ``localhost`` or a
port forward to its own SSH server. A connected computer there is this PC
under another name, and a thread placed on it would quietly run here while
the app says "another computer". The proof is the server's host key: it is
one of this machine's own SSH server keys.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

log = logging.getLogger(__name__)

MESSAGE = (
    "This address leads back to this computer itself: the server answers with this "
    "computer's own SSH identity. Enter the address of the other computer."
)


def host_key_dir() -> Path:
    """Where this machine's OpenSSH server keeps its host keys."""
    if sys.platform == "win32":
        return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "ssh"
    return Path("/etc/ssh")


def _key_id(line: str) -> str:
    """``type base64`` of an OpenSSH public key line, without its comment."""
    parts = line.split()
    return f"{parts[0]} {parts[1]}" if len(parts) >= 2 else ""


def _own_host_keys() -> set[str]:
    found: set[str] = set()
    for path in sorted(host_key_dir().glob("ssh_host_*_key.pub")):
        try:
            key = _key_id(path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:  # an unreadable key cannot prove anything either way
            log.info("this machine: host key %s is unreadable (%s)", path, exc)
            continue
        if key:
            found.add(key)
    return found


def is_this_computer(host_key: str | None) -> bool:
    """Whether ``host_key`` (an OpenSSH line) belongs to this machine's SSH server."""
    key = _key_id(host_key or "")
    return bool(key) and key in _own_host_keys()
