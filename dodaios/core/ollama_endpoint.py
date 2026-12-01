"""Where a local Ollama server is and how long to wait for it.

Pure helpers, shared by the Ollama brain (``dodaios.plugins.brain.ollama``) and the
modules that list, pull and profile local models, so they live below both.
"""

from __future__ import annotations

import os

import httpx

DEFAULT_SERVER_ROOT = "http://localhost:11434"

# Local server: an unreachable endpoint must fail fast (2 s) so the fallback
# chain moves on, while a slow CPU-bound generation may legitimately stream
# for minutes — hence the wide read timeout.
CLIENT_TIMEOUT = httpx.Timeout(connect=2.0, read=120.0, write=30.0, pool=30.0)


def normalize_server_root(url: str) -> str:
    """Normalize a user/env-supplied Ollama address to a bare server root.

    Accepts ``host:port``, a full URL, a trailing slash, or a pasted ``…/v1``
    / ``…/api`` suffix and always returns ``scheme://host[:port]`` so callers
    append ``/v1`` (chat) or ``/api/...`` (native) themselves. ``0.0.0.0`` is
    a server BIND address, not a client target (connecting to it fails on
    Windows), so it maps to localhost.
    """
    root = (url or "").strip().rstrip("/")
    if not root:
        return DEFAULT_SERVER_ROOT
    if "://" not in root:
        root = f"http://{root}"
    for suffix in ("/v1", "/api"):
        if root.endswith(suffix):
            root = root[: -len(suffix)]
    root = root.replace("://0.0.0.0", "://localhost")
    return root.rstrip("/")


def default_server_root() -> str:
    """Vendor-default server root: ``OLLAMA_HOST`` if set, else localhost.

    Ollama's own CLI honors ``OLLAMA_HOST`` for both serving and connecting,
    so a user who moved their server declares it exactly once.
    """
    return normalize_server_root(os.environ.get("OLLAMA_HOST") or DEFAULT_SERVER_ROOT)


def server_root() -> str:
    """The configured Ollama server root (override → OLLAMA_HOST → localhost)."""
    from dodaios.core import config as cfg

    endpoint = cfg.resolve_provider_endpoint(
        "ollama", vendor_default_base_url=default_server_root()
    )
    return normalize_server_root(endpoint.base_url or default_server_root())
