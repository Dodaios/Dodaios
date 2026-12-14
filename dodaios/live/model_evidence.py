"""Public model cards corroborate account listings before an automatic Live upgrade.

The project model list alone has no endpoint or price information. The caller
owns account isolation, freshness, selection and pins. Only public, strictly
numeric releases in a supported product line can reach the documentation host.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx

log = logging.getLogger(__name__)
_NUMBER = r"[1-9][0-9]?(?:\.[1-9][0-9]?)?"
_PUBLIC = re.compile(rf"gpt-(?:live-({_NUMBER})|({_NUMBER})-(sol|astra|luna))")
_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Audited against https://developers.openai.com/api/docs/models/{id}.md and
# /api/docs/guides/reasoning. Deprecated releases remain available as pins only.
_KNOWN = {
    "gpt-live-1.1": (),
    "gpt-6.1-sol": _EFFORTS,
    "gpt-6.2-sol": _EFFORTS,
    "gpt-6.2-astra": _EFFORTS,
    "gpt-6.3-astra": _EFFORTS,
    "gpt-6-luna": ("none", *_EFFORTS),
}
# Active and standby per minute, or input, cached input, writes and output per million.
_PRICES = {
    "live": ("0.05", "0.02"),
    "sol": ("2", "0.1", "2.5", "10"),
    "astra": ("8", "0.4", "10", "40"),
    "luna": ("0.1", "0.01", "0.125", "0.5"),
}
_TIMEOUT_S = 4.0
_MAX_BYTES = 64 * 1024


def model_line(model: str) -> str:
    """Identify a candidate line only. Membership does not establish support."""
    match = _PUBLIC.fullmatch(model)
    return (match[3] or "live") if match else ""


def version(model: str) -> tuple[int, ...]:
    """Compare releases numerically, including two-digit minor versions."""
    match = _PUBLIC.fullmatch(model)
    return tuple(map(int, (match[1] or match[2]).split("."))) if match else ()


def _section(card: str, heading: str) -> str:
    parts = card.split(f"\n## {heading}\n")
    return parts[1].split("\n## ", 1)[0] if len(parts) == 2 else ""


def _same_price(pricing: str, line: str) -> bool:
    names: tuple[str, ...]
    if line == "live":
        names, unit = ("Active", "Standby"), "minute"
    else:
        names, unit = ("Input", "Cached input", "Cache writes", "Output"), "1M tokens"
    for name, price in zip(names, _PRICES[line], strict=True):
        rows = [r for r in pricing.splitlines() if r.startswith(f"| {name} |")]
        suffix = "0*" if "." in price else r"(?:\.0+)?"
        expected = rf"\| {name} \| \${re.escape(price)}{suffix} \| {unit} \|"
        if len(rows) != 1 or not re.fullmatch(expected, rows[0]):
            return False
    return True


def _efforts(intro: str) -> tuple[str, ...]:
    # Only an affirmative list, never a mention such as "rejects ... none".
    match = re.search(
        r"(?:^|\n|\. )"
        r"(?:`reasoning\.effort` supports |For a fixed \[reasoning effort\]\([^)]+\), choose )"
        r"((?:`[a-z]+`(?: \(default\))?(?:,? (?:or |and )?)?)+)\.",
        re.sub(r",\s+", ", ", intro),
    )
    listed = set(re.findall(r"`([a-z]+)`", match[1])) if match else set()
    if not listed.intersection(_EFFORTS):
        return ()
    return tuple(level for level in ("none", *_EFFORTS) if level in listed)


def _check_card(model: str, card: str) -> tuple[str, ...] | None:
    line = model_line(model)
    intro = card.split("\n## ", 1)[0]
    if not line:
        return None
    if re.findall(r"^Model ID: `([^`\n]+)`$", intro, re.M) != [model]:
        return None
    if "deprecated" in intro.lower() or not _same_price(_section(card, "Pricing"), line):
        return None
    details = _section(card, "Model details").splitlines()
    endpoint = "Live" if line == "live" else "Responses"
    endpoints = [
        row for row in _section(card, "Endpoints").splitlines() if row.startswith(f"| {endpoint} |")
    ]
    features = set(_section(card, "Supported features").splitlines())
    if not {"- streaming", "- function_calling"} <= features:
        return None
    if line == "live":
        if (
            endpoints == ["| Live | `v1/live/sessions` | Supported |"]
            and "- Input modalities: audio, text" in details
            and "- Output modalities: audio, text" in details
        ):
            return ()
        return None
    if (
        endpoints == ["| Responses | `v1/responses` | Supported |"]
        and {
            "- Input modalities: text, image",
            "- Input modalities: text, image, audio",
        }.intersection(details)
        and "- Output modalities: text" in details
        and "- Reasoning token support" in details
        and {"- image_input", "- web_search"} <= features
        and "- web_search" in _section(card, "Supported tools").splitlines()
    ):
        return _efforts(intro) or None
    return None


async def _lookup(
    client: httpx.AsyncClient,
    model: str,
    previous: tuple[str, ...] | None,
) -> tuple[str, ...] | None:
    import httpx

    url = f"https://developers.openai.com/api/docs/models/{model}.md"
    try:
        async with asyncio.timeout(_TIMEOUT_S), client.stream("GET", url) as response:
            if response.status_code == 429 or response.status_code >= 500:
                return previous
            if response.status_code != 200:
                return None
            if response.headers.get("content-type", "").split(";")[0] != "text/markdown":
                return None
            if response.headers.get("content-encoding", "identity") != "identity":
                return None
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > _MAX_BYTES:
                    return None
                body.extend(chunk)
            return _check_card(model, body.decode("utf-8").replace("\r\n", "\n"))
    except UnicodeError:
        return None  # An unreadable card is not evidence of compatibility.
    except (httpx.HTTPError, OSError, TimeoutError) as exc:
        log.debug("Live model card unavailable (%s)", type(exc).__name__)
        return previous


async def verified_models(
    ids: set[str],
    *,
    previous: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Intersect the credential's IDs with audited or freshly verified releases."""
    result = {key: value for key, value in _KNOWN.items() if key in ids}
    candidates: list[str] = []
    for line in _PRICES:
        latest = max(version(key) for key in _KNOWN if model_line(key) == line)
        new = (key for key in ids if model_line(key) == line and version(key) > latest)
        candidates.extend(sorted(new, key=version, reverse=True)[:2])
    if not candidates:
        return result

    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=_TIMEOUT_S,
            trust_env=False,
            follow_redirects=False,
            headers={"Accept": "text/markdown", "Accept-Encoding": "identity"},
        ) as client:
            checked = await asyncio.gather(
                *(_lookup(client, key, (previous or {}).get(key)) for key in candidates)
            )
            for key, efforts in zip(candidates, checked, strict=True):
                if efforts is not None:
                    result[key] = efforts
    except (httpx.HTTPError, OSError) as exc:
        log.debug("Live model documentation unavailable (%s)", type(exc).__name__)
    return result
