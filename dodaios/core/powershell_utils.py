"""Safe Windows PowerShell invocation and quoting primitives.

PowerShell treats five characters as single-quote string delimiters: ASCII
``'`` (U+0027) plus the Unicode curly/low single quotes U+2018, U+2019,
U+201A, and U+201B. Escaping only ASCII ``'`` allows Unicode smart-quote
breakout. All PowerShell script builders should either pass dynamic values via
environment variables or quote through :func:`ps_single_quote` and invoke
:func:`system_powershell_exe` with ``-EncodedCommand``.
"""

from __future__ import annotations

import base64
import os
import shutil
from pathlib import Path
from typing import Final

#: Every character PowerShell's lexer accepts as a single-quote delimiter.
_PS_SINGLE_QUOTES: Final[tuple[str, ...]] = (
    "'",
    "\u2018",  # LEFT SINGLE QUOTATION MARK
    "\u2019",  # RIGHT SINGLE QUOTATION MARK
    "\u201a",  # SINGLE LOW-9 QUOTATION MARK
    "\u201b",  # SINGLE HIGH-REVERSED-9 QUOTATION MARK
)


def system_powershell_exe() -> str | None:
    """Return the trusted system Windows PowerShell executable when available."""
    if os.name == "nt":
        system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
        pinned = (
            Path(system_root)
            / "System32"
            / "WindowsPowerShell"
            / "v1.0"
            / "powershell.exe"
        )
        if pinned.is_file():
            return str(pinned)
    return shutil.which("powershell") or shutil.which("pwsh")


def ps_single_quote(value: object) -> str:
    """Escape ``value`` for embedding inside a single-quoted PowerShell literal.

    Doubles ASCII single quotes and normalizes/doubles Unicode single-quote
    delimiters (U+2018-U+201B) so no character can terminate the literal.
    """
    text = str(value).replace("\x00", "")
    for quote_char in _PS_SINGLE_QUOTES:
        text = text.replace(quote_char, "''")
    return text


def encode_ps_command(script: str) -> str:
    """Encode a PowerShell script as UTF-16LE Base64 for ``-EncodedCommand``."""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


__all__ = [
    "encode_ps_command",
    "ps_single_quote",
    "system_powershell_exe",
]
