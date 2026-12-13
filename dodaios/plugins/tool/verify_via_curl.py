"""VerifyViaCurlTool — HTTP check for Jarvis-Agent worker verification."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import math
from typing import Any
from urllib.parse import urljoin, urlsplit

from dodaios.core.protocols import ExecutionContext, ToolResult

log = logging.getLogger(__name__)

_MAX_REDIRECTS = 5
_MAX_BODY_CHARS = 1_048_576  # 1 MiB safety ceiling when inspecting response text
_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
    }
)
_BLOCKED_LOOPBACK_API_PREFIXES = (
    "/api/control",
    "/api/config",
    "/api/settings",
    "/api/secrets",
    "/api/ui",
    "/api/self-mod",
    "/api/mobile",
    "/api/computers",
    "/api/agent-chat",
    "/api/agentic-ide",
)


def _dodaios_ports() -> set[int]:
    ports = {47821}
    try:
        from dodaios.core.config import load_config

        cfg = load_config()
        port = getattr(getattr(cfg, "ui", None), "port", None)
        if isinstance(port, int) and port > 0:
            ports.add(port)
    except Exception:  # broad-except: fallback to default port if config cannot load
        log.debug("verify_via_curl: config load failed, using default port", exc_info=True)
    return ports


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return ip.is_loopback
    except ValueError:  # hostname rather than IP literal
        log.debug("verify_via_curl: non-IP loopback check for %r", host)
        return False


def _validate_target_url(url: str) -> str | None:
    """Return an error message if ``url`` targets a blocked SSRF destination."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "url must use http:// or https:// with a valid host"
    host = parsed.hostname.strip().rstrip(".").lower()
    if host in _BLOCKED_METADATA_HOSTS:
        return f"blocked destination host: {host}"
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            return f"blocked link-local or unspecified address: {host}"
    except ValueError:  # hostname rather than IP literal
        log.debug("verify_via_curl: host %r is not an IP literal", host)
    if _is_loopback_host(host):
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if port in _dodaios_ports():
            return "blocked loopback request to Dodaios API port"
        path = (parsed.path or "").lower()
        if any(path == p or path.startswith(f"{p}/") for p in _BLOCKED_LOOPBACK_API_PREFIXES):
            return "blocked loopback request to internal API path"
    return None


class VerifyViaCurlTool:
    name = "verify_via_curl"
    description = (
        "Checks a URL via HTTP GET. Returns success if status 200 "
        "and an optional substring is found in the body."
    )
    risk_tier = "safe"
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "URL to check."},
            "expected_substring": {
                "type": "string",
                "description": "Optional substring expected in the body.",
                "default": "",
            },
            "timeout_s": {
                "type": "number",
                "description": "Timeout in seconds (default 5).",
                "default": 5.0,
            },
        },
        "required": ["url"],
    }

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        url = (args.get("url") or "").strip()
        if not url:
            return ToolResult(success=False, output=None, error="url is empty")
        blocked = _validate_target_url(url)
        if blocked is not None:
            return ToolResult(success=False, output=None, error=blocked)
        substring = (args.get("expected_substring") or "").strip()
        # Clamp the model-controlled timeout to a sane range: a 0/negative
        # value would hang forever, an unbounded huge one lets a single call
        # wedge the caller for arbitrarily long.
        raw_timeout = args.get("timeout_s")
        try:
            timeout_val = float(raw_timeout) if raw_timeout else 5.0
        except (TypeError, ValueError):
            log.debug("verify_via_curl: invalid timeout_s=%r, defaulting to 5s", raw_timeout)
            timeout_val = 5.0
        if not math.isfinite(timeout_val):
            timeout_val = 5.0
        timeout = min(max(timeout_val, 0.5), 30.0)

        try:
            import httpx

            current_url = url
            r: Any = None
            for _ in range(_MAX_REDIRECTS + 1):
                # httpx.get is synchronous — run it off the event loop so a slow/
                # unreachable host cannot block every other in-flight task.
                # Redirects are validated per hop so an external server cannot
                # bounce a safe check onto localhost control routes or metadata.
                r = await asyncio.to_thread(
                    httpx.get, current_url, timeout=timeout, follow_redirects=False
                )
                status = getattr(r, "status_code", 0)
                headers = getattr(r, "headers", None) or {}
                location = headers.get("location") if status in {301, 302, 303, 307, 308} else None
                if not location:
                    break
                next_url = urljoin(current_url, str(location))
                blocked_hop = _validate_target_url(next_url)
                if blocked_hop is not None:
                    return ToolResult(
                        success=False,
                        output=None,
                        error=f"Redirect refused: {blocked_hop}",
                    )
                current_url = next_url
            else:
                return ToolResult(success=False, output=None, error="Too many redirects")

            if r.status_code != 200:
                return ToolResult(
                    success=False,
                    output=f"HTTP {r.status_code} for {url}",
                )
            body_text = (r.text or "")[:_MAX_BODY_CHARS]
            if substring and substring not in body_text:
                return ToolResult(
                    success=False,
                    output=f"Substring '{substring}' not found in body of {url}",
                )
            return ToolResult(
                success=True,
                output=f"HTTP 200 OK ({url})" + (f" — '{substring}' found" if substring else ""),
            )
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.debug("execute: failed; carrying on with the fallback", exc_info=True)
            return ToolResult(success=False, output=None, error=f"Request failed: {exc}")
