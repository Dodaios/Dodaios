"""Validation helpers shared by settings routes."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import HTTPException


def validate_team_proxy_url(url: str) -> None:
    """Validate a configured team-proxy base URL (HTTPS or loopback HTTP only)."""
    if not url:
        return
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise HTTPException(status_code=400, detail="Team proxy url contains invalid characters.")
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    is_loopback = host in {"localhost", "127.0.0.1", "::1"}
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="Team proxy url must not embed credentials.")
    if parsed.scheme not in {"https", "http"} or not host:
        raise HTTPException(status_code=400, detail="Team proxy url must be a valid http(s) URL.")
    if parsed.scheme == "http" and not is_loopback:
        raise HTTPException(
            status_code=400,
            detail="Team proxy url must use https:// for non-loopback hosts.",
        )
