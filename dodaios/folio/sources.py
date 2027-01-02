"""Read bounded public primary sources. Only public subject names leave the project."""

from __future__ import annotations

import asyncio
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from loguru import logger

from dodaios.core.http_guard import public_only_async

if TYPE_CHECKING:
    import httpx

# The model selects subjects locally. A query never contains a private thread, path or name.
SUBJECTS = (
    "accessibility",
    "human computer interaction",
    "information retrieval",
    "software engineering",
    "developer productivity",
    "software testing",
    "program synthesis",
    "agent evaluation",
    "speech recognition",
    "local inference",
    "document processing",
    "task automation",
    "data visualization",
    "performance profiling",
    "distributed systems",
    "data quality",
    "collaborative editing",
    "offline synchronization",
    "machine learning",
    "desktop applications",
    "scientific computing",
    "user experience",
    "knowledge management",
)
_HOSTS = {
    "arxiv.org",
    "github.com",
    "raw.githubusercontent.com",
    "docs.python.org",
    "developer.mozilla.org",
    "www.w3.org",
    "openreview.net",
    "aclanthology.org",
}
_MAX_BYTES = 3_000_000


def source_url(value: str) -> str:
    """Only indexed primary hosts; never follow redirects to a different destination."""
    try:
        url = urlsplit(value)
        if url.scheme != "https" or url.hostname not in _HOSTS or url.port not in (443, None):
            return ""
    except ValueError as exc:
        logger.debug("folio: malformed public source URL ({})", type(exc).__name__)
        return ""
    if url.username or url.password:
        return ""
    parts = url.path.strip("/").split("/")
    if url.hostname == "github.com":
        if len(parts) == 2:
            return f"https://raw.githubusercontent.com/{parts[0]}/{parts[1]}/HEAD/README.md"
        if len(parts) >= 5 and parts[2] == "blob":
            return "https://raw.githubusercontent.com/" + "/".join(parts[:2] + parts[3:])
    if url.hostname == "arxiv.org" and url.path.startswith("/abs/"):
        return "https://arxiv.org/pdf/" + url.path.removeprefix("/abs/")
    return value


async def read_source(client: httpx.AsyncClient, url: str) -> str:
    from dodaios.documents.extract import extract_text

    async with client.stream("GET", url) as response:
        response.raise_for_status()
        mime = response.headers.get("content-type", "").split(";")[0]
        if not (mime.startswith("text/") or mime == "application/pdf"):
            return ""
        body = bytearray()
        async for part in response.aiter_bytes(32768):
            if len(body) + len(part) > _MAX_BYTES:
                return ""
            body.extend(part)
    doc = await asyncio.to_thread(
        extract_text,
        bytes(body),
        filename=PurePosixPath(urlsplit(url).path).name,
        mime=mime,
    )
    return doc.text[:16_000] if doc.ok else ""


async def passages(subject: str) -> list[dict[str, Any]]:
    import httpx

    from dodaios.plugins.tool.search_backends import run_search

    if subject not in SUBJECTS:
        return []
    domains = (
        "(site:arxiv.org OR site:github.com OR site:aclanthology.org OR site:developer.mozilla.org)"
    )
    query = f"{subject} {domains}"
    async with httpx.AsyncClient(timeout=12, trust_env=False, **public_only_async()) as client:
        outcome = await run_search(query, 6, client=client)
        if outcome.status == "unavailable":
            raise ConnectionError("public search unavailable")
        found = []
        for hit in outcome.results[:6]:
            url = source_url(hit.get("url", ""))
            if not url:
                continue
            try:
                async with asyncio.timeout(18):
                    excerpt = await read_source(client, url)
            except (httpx.HTTPError, TimeoutError) as exc:
                logger.debug("folio: source unreadable ({})", type(exc).__name__)
                excerpt = ""
            found.append({"url": url, "text": excerpt, "title": hit.get("title", "")[:240]})
            if sum(bool(row["text"]) for row in found) >= 2:
                break
        return found
