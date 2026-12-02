"""Brain health checker for the bootstrap sequence (Phase 5, CL-4).

Probes a brain provider with a minimal "hi" call and measures the time until
the first BrainDelta or, for an explicit local test, the complete reply.
Every provider is checked through the Brain protocol. The caller decides
what to do with the result.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dodaios.core.protocols import BrainMessage, BrainRequest

if TYPE_CHECKING:
    from dodaios.brain.provider_registry import BrainProviderRegistry
    from dodaios.core.config import BrainTierConfig
    from dodaios.core.protocols import Brain


class BrainConfigError(Exception):
    """Error in the brain-tier configuration (missing key, bad model, …)."""


@dataclass(frozen=True, slots=True)
class HealthResult:
    """Result of a single probe against a provider and model."""
    provider: str
    model: str
    ok: bool
    error: str | None = None
    duration_ms: float = 0.0


_PROBE_REQUEST = BrainRequest(
    messages=(BrainMessage(role="user", content="hi"),),
    max_tokens=8,
    # A connectivity probe does not need deterministic sampling. Some current
    # reasoning/tool models accept only their default temperature of 1, so
    # forcing 0 here turns a healthy provider into a false integration error.
    temperature=1.0,
    stream=True,
)


class BrainHealthChecker:
    """Validates brain providers via a minimal live call."""

    def __init__(self, registry: BrainProviderRegistry) -> None:
        self._registry = registry

    async def probe(
        self,
        provider: str,
        model: str,
        *,
        timeout_s: float = 5.0,
        verify_reply: bool = False,
    ) -> HealthResult:
        """Measure a minimal call, optionally validating its complete text reply."""
        start = time.perf_counter()
        try:
            # Off the loop. Instantiating means the registry's entry-point
            # discovery — which IMPORTS every brain plugin the first time — and
            # the plugin's constructor. On a cold disk that import ran for
            # 15 s ON the event loop while a health sweep probed the providers
            # at boot (2026-08-26 and 2026-08-27, BUG-189), and every WebSocket
            # frame, HTTP route and brain turn stood still behind it.
            brain = await asyncio.to_thread(self._registry.instantiate, provider, model=model)
        except Exception as exc:  # noqa: BLE001
            duration_ms = (time.perf_counter() - start) * 1000.0
            return HealthResult(
                provider=provider,
                model=model,
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=duration_ms,
            )

        try:
            probe = self._verify_reply(brain) if verify_reply else self._drain_first_delta(brain)
            await asyncio.wait_for(probe, timeout=timeout_s)
        except TimeoutError:
            duration_ms = (time.perf_counter() - start) * 1000.0
            return HealthResult(
                provider=provider,
                model=model,
                ok=False,
                error=f"timeout after {timeout_s:.1f}s",
                duration_ms=duration_ms,
            )
        except Exception as exc:  # noqa: BLE001
            duration_ms = (time.perf_counter() - start) * 1000.0
            return HealthResult(
                provider=provider,
                model=model,
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=duration_ms,
            )

        duration_ms = (time.perf_counter() - start) * 1000.0
        return HealthResult(
            provider=provider,
            model=model,
            ok=True,
            error=None,
            duration_ms=duration_ms,
        )

    async def probe_tier(self, tier_config: BrainTierConfig) -> list[HealthResult]:
        """Probes the primary provider and all configured fallbacks sequentially."""
        pairs: list[tuple[str, str]] = [(tier_config.provider, tier_config.model)]
        if tier_config.fallback_provider and tier_config.fallback_model:
            pairs.append((tier_config.fallback_provider, tier_config.fallback_model))
        if tier_config.fallback_provider_2 and tier_config.fallback_model_2:
            pairs.append((tier_config.fallback_provider_2, tier_config.fallback_model_2))

        results: list[HealthResult] = []
        for provider, model in pairs:
            results.append(await self.probe(provider, model))
        return results

    @staticmethod
    async def _drain_first_delta(brain: object) -> None:
        """Fetches the first BrainDelta from the stream and discards the rest."""
        stream = brain.complete(_PROBE_REQUEST)  # type: ignore[attr-defined]
        async for _delta in stream:
            break

    @staticmethod
    async def _verify_reply(brain: Brain) -> None:
        """Observe late stream failures and require user-visible text."""
        has_text = False
        async for delta in brain.complete(_PROBE_REQUEST):
            has_text = has_text or bool((delta.content or "").strip())
        if not has_text:
            raise RuntimeError("The model finished without a text reply.")
