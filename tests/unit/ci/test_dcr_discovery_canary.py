"""Offline unit tests for scripts/ci/check_dcr_discovery_canary.py."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from scripts.ci import check_dcr_discovery_canary as canary


def _mock_transport(routes: dict[str, tuple[int, object]]) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url not in routes:
            return httpx.Response(404, json={"error": "not_found"})
        status, body = routes[url]
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    return httpx.MockTransport(_handler)


def test_load_dcr_targets_reads_shipped_catalog_and_drafts() -> None:
    catalog_only = canary.load_dcr_targets(include_drafts=False)
    ids = {t.plugin_id for t in catalog_only}
    # The fork also ships DCR plugins upstream retired, so the shipped set only has to include these.
    assert ids >= {
        "atlassian", "aws", "cloudflare", "linear", "notion", "stripe", "supabase", "vercel",
    }
    assert len(catalog_only) == len(ids)
    assert all(t.source == "catalog" for t in catalog_only)

    with_drafts = canary.load_dcr_targets(include_drafts=True)
    draft_ids = {t.plugin_id for t in with_drafts if t.source == "draft"}
    assert draft_ids >= {
        "buildkite", "datadog", "grafana", "jam", "neon", "netlify",
        "pipedream", "prisma", "railway", "sentry", "zapier",
    }
    assert len(with_drafts) == len(ids) + len(draft_ids)
    # Shopify uses static PKCE loopback (no DCR registration_endpoint) and must not be listed here.
    assert "shopify" not in draft_ids


def test_load_dcr_targets_supports_only_filter(tmp_path: Path) -> None:
    cat = tmp_path / "seed_catalog.json"
    cat.write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "id": "alpha",
                        "auth": {
                            "mode": "hosted_mcp_oauth_dcr",
                            "discovery_url": "https://alpha.example/.well-known/oauth-protected-resource",
                        },
                    },
                    {
                        "id": "beta",
                        "auth": {
                            "mode": "oauth_pkce_loopback",
                            "authorization_url": "https://beta.example/auth",
                        },
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    filtered = canary.load_dcr_targets(catalog_path=cat, only={"alpha", "beta"})
    assert [t.plugin_id for t in filtered] == ["alpha"]


def test_load_dcr_targets_prefers_dodaios_extension_namespace(tmp_path: Path) -> None:
    cat = tmp_path / "seed_catalog.json"
    cat.write_text(json.dumps({"plugins": []}), encoding="utf-8")
    drafts = tmp_path / "drafts"
    for name, extensions in (
        (
            "modern",
            {
                "io.github.dodaios": {
                    "auth": {
                        "mode": "hosted_mcp_oauth_dcr",
                        "discovery_url": "https://modern.example/.well-known/oauth-protected-resource",
                    }
                }
            },
        ),
        (
            "both",
            {
                "io.github.personaljarvis": {
                    "auth": {
                        "mode": "hosted_mcp_oauth_dcr",
                        "discovery_url": "https://legacy.example/.well-known/oauth-protected-resource",
                    }
                },
                "io.github.dodaios": {
                    "auth": {
                        "mode": "hosted_mcp_oauth_dcr",
                        "discovery_url": "https://preferred.example/.well-known/oauth-protected-resource",
                    }
                },
            },
        ),
    ):
        plugin_dir = drafts / name
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "plugin.json").write_text(
            json.dumps({"name": name, "extensions": extensions}),
            encoding="utf-8",
        )
    targets = {
        t.plugin_id: t.discovery_url
        for t in canary.load_dcr_targets(
            catalog_path=cat, drafts_dir=drafts, include_drafts=True
        )
    }
    assert targets == {
        "modern": "https://modern.example/.well-known/oauth-protected-resource",
        "both": "https://preferred.example/.well-known/oauth-protected-resource",
    }


@pytest.mark.asyncio
async def test_run_canary_handles_rfc9728_direct_rfc8414_and_failures() -> None:
    transport = _mock_transport(
        {
            # RFC 9728 -> RFC 8414 path-inserted discovery
            "https://mcp.one.example/.well-known/oauth-protected-resource/mcp": (
                200,
                {
                    "resource": "https://mcp.one.example/mcp",
                    "authorization_servers": ["https://auth.one.example/v2"],
                },
            ),
            "https://auth.one.example/.well-known/oauth-authorization-server/v2": (
                200,
                {
                    "authorization_endpoint": "https://auth.one.example/authorize",
                    "token_endpoint": "https://auth.one.example/token",
                    "registration_endpoint": "https://auth.one.example/register",
                    "grant_types_supported": ["authorization_code", "refresh_token"],
                },
            ),
            # Direct RFC 8414 auth-server metadata discovery
            "https://mcp.two.example/.well-known/oauth-authorization-server": (
                200,
                {
                    "authorization_endpoint": "https://mcp.two.example/authorize",
                    "token_endpoint": "https://mcp.two.example/token",
                    "registration_endpoint": "https://mcp.two.example/register",
                },
            ),
            # Missing registration_endpoint must fail DCR canary
            "https://mcp.noreg.example/.well-known/oauth-authorization-server": (
                200,
                {
                    "authorization_endpoint": "https://mcp.noreg.example/authorize",
                    "token_endpoint": "https://mcp.noreg.example/token",
                },
            ),
            # Broker health endpoint
            "https://token.dodaios.ai/health": (
                200,
                {
                    "ok": True,
                    "service": "dodaios-token-broker",
                    "configured": ["figma", "google", "slack", "x"],
                    "standby": ["asana", "discord"],
                },
            ),
        }
    )

    targets = [
        canary.DcrTarget(
            plugin_id="one",
            source="catalog",
            discovery_url="https://mcp.one.example/.well-known/oauth-protected-resource/mcp",
        ),
        canary.DcrTarget(
            plugin_id="two",
            source="catalog",
            discovery_url="https://mcp.two.example/.well-known/oauth-authorization-server",
        ),
        canary.DcrTarget(
            plugin_id="noreg",
            source="draft",
            discovery_url="https://mcp.noreg.example/.well-known/oauth-authorization-server",
        ),
    ]
    results, broker = await canary.run_canary(
        targets,
        broker_url="https://token.dodaios.ai/health",
        transport=transport,
    )

    by_id = {r.plugin_id: r for r in results}
    assert by_id["one"].ok is True
    assert by_id["one"].resource == "https://mcp.one.example/mcp"
    assert by_id["one"].supports_refresh_grant is True
    assert by_id["two"].ok is True
    assert by_id["noreg"].ok is False
    assert "registration_endpoint" in by_id["noreg"].error

    assert broker is not None
    assert broker.ok is True
    assert broker.missing_shipped == ()
    assert canary._exit_code(results, broker, warn_drafts=False) == 1  # noqa: SLF001
    assert canary._exit_code(results, broker, warn_drafts=True) == 0  # noqa: SLF001

    report = canary.format_markdown_report(results, broker)
    assert "DCR discovery canary: 2/3 passed" in report
    assert "Token broker (https://token.dodaios.ai/health): PASS" in report


@pytest.mark.asyncio
async def test_probe_broker_health_fails_when_shipped_family_is_standby() -> None:
    transport = _mock_transport(
        {
            "https://token.dodaios.ai/health": (
                200,
                {"ok": True, "configured": ["google"], "standby": ["figma", "slack", "x"]},
            )
        }
    )
    async with httpx.AsyncClient(transport=transport) as client:
        res = await canary.probe_broker_health(
            client,
            "https://token.dodaios.ai/health",
            expected_families={"google", "slack"},
        )
    assert res.ok is False
    assert res.missing_shipped == ("slack",)
    assert "slack" in res.error
