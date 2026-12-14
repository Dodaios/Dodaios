"""Pure-Python Wake-on-LAN magic packet builder and UDP broadcaster.

Works identically on Windows, macOS, and Linux (including headless servers)
with no external dependencies or shell commands.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Final

WOL_PORT: Final[int] = 9
DEFAULT_BROADCAST: Final[str] = "255.255.255.255"

_MAC_SEPARATED_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5}$"
)
_MAC_COMPACT_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{12}$")


def normalize_mac(raw: str) -> str:
    """Validate and normalize a MAC address into canonical ``AA:BB:CC:DD:EE:FF`` form."""
    text = raw.strip()
    if _MAC_SEPARATED_RE.fullmatch(text):
        hex_digits = re.sub(r"[:-]", "", text).upper()
    elif _MAC_COMPACT_RE.fullmatch(text):
        hex_digits = text.upper()
    else:
        raise ValueError("Enter a valid MAC address (for example AA:BB:CC:DD:EE:FF).")
    return ":".join(hex_digits[i : i + 2] for i in range(0, 12, 2))


def normalize_broadcast(raw: str | None) -> str:
    """Validate an optional IPv4 broadcast address (defaults to ``255.255.255.255``)."""
    text = (raw or "").strip()
    if not text:
        return DEFAULT_BROADCAST
    try:
        addr = ipaddress.IPv4Address(text)
    except ValueError as exc:
        raise ValueError(
            "Enter a valid IPv4 broadcast address (for example 192.168.1.255)."
        ) from exc
    return str(addr)


def build_magic_packet(mac: str) -> bytes:
    """Build the standard 102-byte Wake-on-LAN magic packet for ``mac``."""
    canonical = normalize_mac(mac)
    raw_mac = bytes.fromhex(canonical.replace(":", ""))
    return b"\xff" * 6 + raw_mac * 16


def send_magic_packet(mac: str, broadcast: str | None = None) -> tuple[str, str]:
    """Broadcast a Wake-on-LAN UDP magic packet on port 9.

    Returns ``(canonical_mac, resolved_broadcast)``. Raises :class:`ValueError`
    on invalid address syntax or :class:`OSError` if the socket broadcast fails.
    """
    canonical = normalize_mac(mac)
    target = normalize_broadcast(broadcast)
    packet = build_magic_packet(canonical)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (target, WOL_PORT))
    return canonical, target
