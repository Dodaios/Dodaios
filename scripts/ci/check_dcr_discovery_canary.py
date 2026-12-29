#!/usr/bin/env python3
"""Canary check for hosted MCP OAuth 2.1 DCR discovery & token-broker health.

Probes every ``hosted_mcp_oauth_dcr`` plugin in ``seed_catalog.json`` (and
optionally ``dodaios/marketplace/drafts/*/plugin.json``) using the same RFC 9728
and RFC 8414 discovery logic as ``HostedMcpDcrHandler._discover``, verifying
that each provider still serves valid HTTPS authorization, token, and dynamic
registration endpoints before users hit broken metadata.

Optionally probes the Cloudflare token broker's secret-free ``/health``
endpoint and verifies every family in ``SHIPPED_TOKEN_BROKERS`` is configured.

Examples::

    python scripts/ci/check_dcr_discovery_canary.py
    python scripts/ci/check_dcr_discovery_canary.py --include-drafts --check-broker
    python scripts/ci/check_dcr_discovery_canary.py --only notion,linear,vercel --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.branding import (  # noqa: E402
    LEGACY_MARKETPLACE_EXTENSION_NAMESPACES,
    MARKETPLACE_EXTENSION_NAMESPACE,
)
from dodaios.marketplace.auth.oauth_dcr import (  # noqa: E402
    DcrConfig,
    HostedMcpDcrHandler,
    _validate_oauth_url,
)
from dodaios.marketplace.publisher_clients import SHIPPED_TOKEN_BROKERS  # noqa: E402

CATALOG_PATH = REPO_ROOT / "dodaios" / "marketplace" / "seed_catalog.json"
DRAFTS_DIR = REPO_ROOT / "dodaios" / "marketplace" / "drafts"
DEFAULT_BROKER_HEALTH_URL = "https://token.dodaios.ai/health"


@dataclass(frozen=True)
class DcrTarget:
    plugin_id: str
    source: str  # "catalog" or "draft"
    discovery_url: str
    has_fallback: bool = False


@dataclass(frozen=True)
class DcrProbeResult:
    plugin_id: str
    source: str
    discovery_url: str
    ok: bool
    latency_ms: int
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    registration_endpoint: str = ""
    resource: str = ""
    supports_refresh_grant: bool | None = None
    error: str = ""


@dataclass(frozen=True)
class BrokerHealthResult:
    url: str
    ok: bool
    latency_ms: int
    configured: tuple[str, ...] = ()
    standby: tuple[str, ...] = ()
    missing_shipped: tuple[str, ...] = ()
    error: str = ""


def load_dcr_targets(
    *,
    catalog_path: Path = CATALOG_PATH,
    drafts_dir: Path = DRAFTS_DIR,
    include_drafts: bool = False,
    only: set[str] | None = None,
) -> list[DcrTarget]:
    """Collect every ``hosted_mcp_oauth_dcr`` plugin from catalog and optional drafts."""
    targets: list[DcrTarget] = []
    raw_catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    entries = (
        raw_catalog.get("plugins", raw_catalog)
        if isinstance(raw_catalog, dict)
        else raw_catalog
    )
    for item in entries:
        auth = item.get("auth") or {}
        if auth.get("mode") != "hosted_mcp_oauth_dcr":
            continue
        plugin_id = str(item.get("id") or "").strip()
        if only and plugin_id not in only:
            continue
        targets.append(
            DcrTarget(
                plugin_id=plugin_id,
                source="catalog",
                discovery_url=str(auth.get("discovery_url") or "").strip(),
                has_fallback=bool(auth.get("fallback_authorization_endpoint")),
            )
        )

    if include_drafts and drafts_dir.is_dir():
        for manifest in sorted(drafts_dir.glob("*/plugin.json")):
            raw = json.loads(manifest.read_text(encoding="utf-8"))
            extensions = raw.get("extensions") or {}
            ext = next(
                (
                    extensions[ns]
                    for ns in (
                        MARKETPLACE_EXTENSION_NAMESPACE,
                        *LEGACY_MARKETPLACE_EXTENSION_NAMESPACES,
                    )
                    if isinstance(extensions.get(ns), dict)
                ),
                {},
            )
            auth = ext.get("auth") or {}
            if auth.get("mode") != "hosted_mcp_oauth_dcr":
                continue
            plugin_id = str(raw.get("name") or manifest.parent.name).strip()
            if only and plugin_id not in only:
                continue
            targets.append(
                DcrTarget(
                    plugin_id=plugin_id,
                    source="draft",
                    discovery_url=str(auth.get("discovery_url") or "").strip(),
                    has_fallback=bool(auth.get("fallback_authorization_endpoint")),
                )
            )
    return sorted(targets, key=lambda t: (0 if t.source == "catalog" else 1, t.plugin_id))


async def probe_dcr_target(client: httpx.AsyncClient, target: DcrTarget) -> DcrProbeResult:
    """Run live RFC 9728 / RFC 8414 discovery without catalog fallbacks."""
    started = time.monotonic()
    if not target.discovery_url:
        return DcrProbeResult(
            plugin_id=target.plugin_id,
            source=target.source,
            discovery_url="",
            ok=False,
            latency_ms=0,
            error="missing discovery_url",
        )
    handler = HostedMcpDcrHandler(
        DcrConfig(plugin_id=target.plugin_id, discovery_url=target.discovery_url)
    )
    try:
        meta = await handler._discover(client)  # noqa: SLF001 - intentional canary reuse
        auth_ep = _validate_oauth_url(
            meta.get("authorization_endpoint"),
            label="authorization_endpoint",
            allow_loopback_http=False,
        )
        token_ep = _validate_oauth_url(
            meta.get("token_endpoint"),
            label="token_endpoint",
            allow_loopback_http=False,
        )
        reg_ep = _validate_oauth_url(
            meta.get("registration_endpoint"),
            label="registration_endpoint",
            allow_loopback_http=False,
        )
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return DcrProbeResult(
            plugin_id=target.plugin_id,
            source=target.source,
            discovery_url=target.discovery_url,
            ok=False,
            latency_ms=int((time.monotonic() - started) * 1000),
            error=str(exc),
        )

    grant_types = meta.get("grant_types_supported")
    supports_refresh: bool | None = (
        "refresh_token" in grant_types if isinstance(grant_types, list) else None
    )
    return DcrProbeResult(
        plugin_id=target.plugin_id,
        source=target.source,
        discovery_url=target.discovery_url,
        ok=True,
        latency_ms=int((time.monotonic() - started) * 1000),
        authorization_endpoint=auth_ep,
        token_endpoint=token_ep,
        registration_endpoint=reg_ep,
        resource=str(getattr(handler, "_discovered_resource", "") or ""),
        supports_refresh_grant=supports_refresh,
    )


async def probe_broker_health(
    client: httpx.AsyncClient,
    url: str = DEFAULT_BROKER_HEALTH_URL,
    expected_families: set[str] | None = None,
) -> BrokerHealthResult:
    """Verify the token broker ``/health`` endpoint and expected shipped families."""
    started = time.monotonic()
    required = set(SHIPPED_TOKEN_BROKERS) if expected_families is None else set(expected_families)
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        return BrokerHealthResult(
            url=url,
            ok=False,
            latency_ms=int((time.monotonic() - started) * 1000),
            error=str(exc),
        )

    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return BrokerHealthResult(
            url=url,
            ok=False,
            latency_ms=int((time.monotonic() - started) * 1000),
            error="broker health payload missing ok=true",
        )
    configured = tuple(sorted(str(x) for x in (payload.get("configured") or [])))
    standby = tuple(sorted(str(x) for x in (payload.get("standby") or [])))
    missing = tuple(sorted(required - set(configured)))
    return BrokerHealthResult(
        url=url,
        ok=len(missing) == 0,
        latency_ms=int((time.monotonic() - started) * 1000),
        configured=configured,
        standby=standby,
        missing_shipped=missing,
        error=f"missing shipped broker families: {', '.join(missing)}" if missing else "",
    )


async def run_canary(
    targets: list[DcrTarget],
    *,
    request_timeout: float = 12.0,
    concurrency: int = 8,
    broker_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[list[DcrProbeResult], BrokerHealthResult | None]:
    """Run all DCR discovery probes (and optional broker health) concurrently."""
    sem = asyncio.Semaphore(max(1, concurrency))

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(request_timeout),
        follow_redirects=True,
        headers={"Accept": "application/json", "User-Agent": "dodaios-dcr-canary/1.0"},
        transport=transport,
    ) as client:

        async def _bounded(target: DcrTarget) -> DcrProbeResult:
            async with sem:
                return await probe_dcr_target(client, target)

        results = list(await asyncio.gather(*(_bounded(t) for t in targets)))
        broker = await probe_broker_health(client, broker_url) if broker_url else None
    return results, broker


def format_markdown_report(
    results: list[DcrProbeResult], broker: BrokerHealthResult | None
) -> str:
    """Format canary results as a compact Markdown summary."""
    lines: list[str] = []
    if broker is not None:
        status = "PASS" if broker.ok else f"FAIL ({broker.error})"
        lines.append(f"Token broker ({broker.url}): {status} [{broker.latency_ms} ms]")
        if broker.configured:
            lines.append(f"  configured: {', '.join(broker.configured)}")
        if broker.standby:
            lines.append(f"  standby:    {', '.join(broker.standby)}")
        lines.append("")

    passed = sum(1 for r in results if r.ok)
    lines.append(f"DCR discovery canary: {passed}/{len(results)} passed")
    lines.append("")
    lines.append("| plugin | source | status | ms | detail |")
    lines.append("|---|---|---|---|---|")
    for r in results:
        status = "PASS" if r.ok else "FAIL"
        detail = r.registration_endpoint if r.ok else r.error
        lines.append(f"| {r.plugin_id} | {r.source} | {status} | {r.latency_ms} | {detail} |")
    return "\n".join(lines)


def _exit_code(
    results: list[DcrProbeResult],
    broker: BrokerHealthResult | None,
    *,
    warn_drafts: bool,
) -> int:
    if broker is not None and not broker.ok:
        return 1
    for r in results:
        if r.ok:
            continue
        if warn_drafts and r.source == "draft":
            continue
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--include-drafts", action="store_true", help="Also probe DCR draft plugins."
    )
    parser.add_argument(
        "--warn-drafts",
        action="store_true",
        help="Report draft failures without failing exit code.",
    )
    parser.add_argument("--only", default="", help="Comma-separated plugin IDs to probe.")
    parser.add_argument(
        "--timeout", type=float, default=12.0, help="Per-request timeout in seconds."
    )
    parser.add_argument("--concurrency", type=int, default=8, help="Max concurrent probes.")
    parser.add_argument(
        "--check-broker",
        action="store_true",
        help="Also probe the token broker /health endpoint.",
    )
    parser.add_argument(
        "--broker-url", default=DEFAULT_BROKER_HEALTH_URL, help="Broker /health URL."
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    only = {item.strip() for item in args.only.split(",") if item.strip()} or None
    targets = load_dcr_targets(include_drafts=args.include_drafts, only=only)
    results, broker = asyncio.run(
        run_canary(
            targets,
            request_timeout=args.timeout,
            concurrency=args.concurrency,
            broker_url=args.broker_url if args.check_broker else None,
        )
    )

    if args.as_json:
        payload: dict[str, Any] = {
            "passed": sum(1 for r in results if r.ok),
            "total": len(results),
            "results": [asdict(r) for r in results],
        }
        if broker is not None:
            payload["broker"] = asdict(broker)
        print(json.dumps(payload, indent=2))
    else:
        print(format_markdown_report(results, broker))
    return _exit_code(results, broker, warn_drafts=args.warn_drafts)


if __name__ == "__main__":
    raise SystemExit(main())
