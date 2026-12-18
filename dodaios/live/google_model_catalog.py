"""Verify AI Studio Live releases in the background, never during a call.

ListModels proves account visibility and the bidirectional method. Only public
release slugs go to the documentation host, without credentials. A model card
must independently confirm the adapter's default turn contract and tariffs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from typing import TYPE_CHECKING

from dodaios.live.catalog_identity import credential_tag

if TYPE_CHECKING:
    import httpx

log = logging.getLogger(__name__)
_BASE = "gemini-4-live"
_PUBLIC = re.compile(r"gemini-([1-9][0-9]?(?:\.[1-9][0-9]?)?)-live")
_TTL = 6 * 3600
_RETRY = 300
_LIST = "https://generativelanguage.googleapis.com/v1beta/models"
_CARDS = "https://aistudio.google.com/docs/models/"
_cache: dict[bytes, tuple[float, str]] = {}
_busy: set[bytes] = set()
_lock = threading.Lock()


def latest_google_model(key: str) -> str:
    """Snapshot for a new unpinned call. An empty result keeps the adapter default."""
    with _lock:
        return _cache.get(credential_tag("gemini-live", key), (0, ""))[1]


def _version(model: str) -> tuple[int, ...]:
    match = _PUBLIC.fullmatch(model)
    return tuple(map(int, match[1].split("."))) if match else ()


def _compatible(model: str, card: str) -> bool:
    # Google's Markdown model cards use structured badges and per-modality rows.
    # Fail closed if that layout changes or describes a different billing tier.
    flat = " ".join(card.split())
    if "deprecated" in flat.lower() or re.findall(r"Stable: `([^`]+)`", flat) != [model]:
        return False
    for name in ("Audio generation", "Function calling", "Live API"):
        badges = re.findall(
            rf'\[\*\*{name}\*\*\]\([^)]+\) {{% badge type="([^"]+)"', flat,
        )
        if badges != ["supported"]:
            return False
    intro = flat.split("## Documentation", 1)[0]
    if not re.search(
        r"default mode\*\* \(omit `thinking_level` or set `MINIMAL`\).{0,240}"
        r"Supports (?:both asynchronous \(`NON_BLOCKING`\) and )?"
        r"synchronous \(`BLOCKING`\) function calls", intro,
    ):
        return False
    if not re.search(
        rf"From `{_BASE}`:\*\* [^`.]{{1,100}}`{re.escape(model)}`\. "
        r"Omit `thinking_level`(?: or set `MINIMAL`)? to (?:keep|preserve) "
        r"(?:the same )?`turnComplete` lifecycle and function calling behavior\.", flat,
    ):
        return False
    pricing = flat.split("## Pricing ")
    if len(pricing) != 2:
        return False
    rows = pricing[1].split("{% /table %}", 1)[0].strip().split(" --- ")
    return (
        len(rows) >= 3
        and rows[0].endswith("* Feature * Free Tier * Paid Tier, per 1M tokens in USD")
        and rows[1] == (
            "* Input price * Free of charge * $0.75 (text) $3.00 or $0.005/min (audio) "
            "$1.00 or $0.002/min (image/video)"
        )
        and rows[2] == (
            "* Output price (including thinking tokens) * Free of charge * $4.50 (text) "
            "$12.00 or $0.018/min (audio)"
        )
    )


class _AccessDenied(Exception):
    """The account explicitly refused ListModels, unlike a local I/O error."""


async def _read(client: httpx.AsyncClient, url: str, *, key: str = "") -> str:
    media = "application/json" if key else "text/markdown"
    limit = 2 * 1024 * 1024 if key else 64 * 1024
    headers = {"Accept": media, "Accept-Encoding": "identity"}
    if key:
        headers["x-goog-api-key"] = key
    async with client.stream("GET", url, headers=headers) as response:
        if key and response.status_code in {401, 403}:
            raise _AccessDenied
        response.raise_for_status()
        kind = response.headers.get("content-type", "").split(";")[0]
        if response.status_code != 200 or kind != media:
            raise ValueError("Unexpected catalog response")
        if response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("Unexpected catalog encoding")
        raw = bytearray()
        async for chunk in response.aiter_bytes():
            if len(raw) + len(chunk) > limit:
                raise ValueError("Catalog size limit exceeded")
            raw.extend(chunk)
        return raw.decode("utf-8")


async def _listed(client: httpx.AsyncClient, key: str) -> set[str]:
    # 1000 is the documented maximum. A partial response cannot prove removals.
    listing = json.loads(await _read(client, _LIST + "?pageSize=1000", key=key))
    if not isinstance(listing, dict) or listing.get("nextPageToken"):
        raise ValueError("Incomplete model listing")
    rows = listing.get("models")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Empty model listing")
    candidates = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise ValueError("Malformed model listing")
        name = row["name"].removeprefix("models/")
        methods = row.get("supportedGenerationMethods")
        if _version(name) <= _version(_BASE):
            continue
        if not isinstance(methods, list):
            raise ValueError("Missing supported methods")
        if (
            "bidiGenerateContent" in methods
            and isinstance(row.get("inputTokenLimit"), int)
            and row["inputTokenLimit"] >= 131_072
            and isinstance(row.get("outputTokenLimit"), int)
            and row["outputTokenLimit"] >= 65_536
        ):
            candidates.add(name)
    return candidates


async def _select(client: httpx.AsyncClient, candidates: set[str], previous: str) -> str:
    newer = (m for m in candidates if _version(m) > _version(previous))
    check = sorted(newer, key=_version, reverse=True)[:2]
    if previous:
        check.append(previous)
    for model in check:
        if _compatible(model, await _read(client, f"{_CARDS}{model}.md")):
            return model
        log.warning("Google Live upgrade skipped: compatibility or pricing unconfirmed")
    return ""


async def refresh_google_models(key: str) -> None:
    """Refresh once per key and interval. A transient failure keeps the last pick."""
    if not key.startswith(("AIza", "AQ.")):
        return
    import httpx

    from dodaios.core import google_genai

    # No extra route probe. Ambiguous keys wait for the provider's decision.
    if google_genai._resolve_preamble(key)[1] != "aistudio":
        return
    fingerprint = credential_tag("gemini-live", key)
    with _lock:
        deadline, chosen = _cache.get(fingerprint, (0.0, ""))
        if fingerprint in _busy or deadline > time.monotonic():
            return
        _busy.add(fingerprint)
    delay = _RETRY
    try:
        async with asyncio.timeout(10), httpx.AsyncClient(
            timeout=4, follow_redirects=False, trust_env=False,
        ) as client:
            candidates = await _listed(client, key)
            if chosen and chosen not in candidates:
                log.warning("Google Live upgrade no longer available to this account")
                floor, chosen = _version(chosen), ""
                candidates = {m for m in candidates if _version(m) > floor}
            chosen = await _select(client, candidates, chosen)
        delay = _TTL
    except _AccessDenied:
        chosen = ""
        log.warning("Google Live catalog access denied; automatic upgrade unavailable")
    except (httpx.HTTPError, OSError, ValueError, RecursionError) as exc:
        log.info("Google Live catalog refresh unavailable (%s)", type(exc).__name__)
    finally:
        with _lock:
            _cache[fingerprint] = (time.monotonic() + delay, chosen)
            _busy.remove(fingerprint)
