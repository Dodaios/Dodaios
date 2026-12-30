"""Regex-only secret/PII guard for wiki page bodies (AP-2).

Wiki pages now persist deliberately (the curator's ``create``/``update``
operations land on disk and are full-text indexed). A page body that
contains an API key, bearer token, password, or other long opaque
credential must never be written: it would leak the secret into the
vault, the FTS index, and any ``wiki-recall`` voice readback.

This module is the deterministic, **regex-only** gate (no LLM call —
the write path must stay fast and offline; cf. AP-11 on the voice
path). It is a pure function: ``contains_secret(body) -> bool`` plus a
diagnostic ``find_secrets(body) -> list[str]`` returning the names of
the patterns that fired (for logging, never the matched value).

The patterns are those of ``dodaios/core/redact.py``, the one list the logs are
masked with: what that masks, this refuses. One exception: the ``key=``, ``token=``
or ``ticket=`` of a web link alone is no reason, since shared albums, orders and
events have one. A value there that looks like a key by itself is refused.

Deliberately conservative: a few prose words ("the password is on the
sticky note") trip the ``password:`` rule only when followed by a
value-shaped token, so ordinary biographical notes pass. False
positives are cheaper than a leaked credential — a blocked page is
reported, never silently dropped.
"""

from __future__ import annotations

import re
from typing import Final

from dodaios.core.redact import secret_kinds

_LINK: Final = re.compile(r"(?i)https?://[^\s\"'<>]+")
_LINK_LABEL: Final = re.compile(r"(?i)(?<=[?&;#])(?:key|token|ticket)=")


def find_secrets(body: str) -> list[str]:
    """Return the names of every secret pattern that matches ``body``.

    Pure function. Returns the *pattern names* (e.g. ``"openai_key"``),
    never the matched substring — the caller logs these names without
    ever echoing the credential itself.
    """
    return secret_kinds(_LINK.sub(lambda link: _LINK_LABEL.sub("", link.group()), body or ""))


def contains_secret(body: str) -> bool:
    """``True`` if ``body`` matches any credential/secret shape."""
    return bool(find_secrets(body))


__all__ = ["contains_secret", "find_secrets"]
