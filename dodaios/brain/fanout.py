"""Multi-engine fan-out ("Ask Several Engines") with local-only privacy gating.

Runs a prompt concurrently across 2-4 configured providers/models using
``asyncio.gather`` with per-engine timeouts and deterministic task cancellation
cleanup. When ``local_only=True``, every target's real resolved endpoint
(``base_url`` override, ``OLLAMA_HOST``, team proxy, or vendor default) is
classified as ``local`` or ``remote`` before any call is made, and remote
destinations are blocked without touching the network.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from dodaios.brain.ollama_runtime import host_kind
from dodaios.core import config as cfg
from dodaios.core.protocols import BrainMessage, BrainRequest

log = logging.getLogger(__name__)

MIN_ENGINES: Final[int] = 2
MAX_ENGINES: Final[int] = 4
DEFAULT_TIMEOUT_S: Final[float] = 30.0
MIN_TIMEOUT_S: Final[float] = 1.0
MAX_TIMEOUT_S: Final[float] = 120.0
MAX_PROMPT_CHARS: Final[int] = 16_000

Locality = Literal["local", "remote"]
AnswerStatus = Literal["ok", "timeout", "error", "blocked"]

#: Vendor defaults for providers whose base URL is fixed unless overridden.
_VENDOR_DEFAULT_URLS: Final[dict[str, str]] = {
    "claude-api": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com",
    "openrouter": "https://openrouter.ai/api/v1",
    "grok": "https://api.x.ai/v1",
    "deepseek": "https://api.deepseek.com",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "vertex": "https://aiplatform.googleapis.com",
    "litellm": "http://localhost:4000/v1",
    "omniroute": "http://localhost:20128/v1",
}


@dataclass(frozen=True, slots=True)
class FanOutTarget:
    """One engine to query during a multi-engine fan-out."""

    provider: str
    model: str | None = None
    label: str = ""

    @property
    def display_label(self) -> str:
        if self.label.strip():
            return self.label.strip()
        if self.model:
            return f"{self.provider}/{self.model}"
        return self.provider


@dataclass(frozen=True, slots=True)
class EngineAnswer:
    """Structured per-engine outcome of a fan-out run."""

    provider: str
    model: str
    label: str
    status: AnswerStatus
    locality: Locality
    text: str = ""
    error: str | None = None
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "label": self.label,
            "status": self.status,
            "locality": self.locality,
            "text": self.text,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True, slots=True)
class FanOutResult:
    """Aggregated result of a multi-engine fan-out."""

    prompt: str
    local_only: bool
    answers: tuple[EngineAnswer, ...]
    summary: str | None = None
    duration_ms: int = 0

    @property
    def succeeded_count(self) -> int:
        return sum(1 for a in self.answers if a.status == "ok")

    @property
    def blocked_count(self) -> int:
        return sum(1 for a in self.answers if a.status == "blocked")

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt": self.prompt,
            "local_only": self.local_only,
            "answers": [a.to_dict() for a in self.answers],
            "summary": self.summary,
            "duration_ms": self.duration_ms,
            "succeeded_count": self.succeeded_count,
            "blocked_count": self.blocked_count,
        }


EngineCaller = Callable[[FanOutTarget, str], Awaitable[str]]
SummarySynthesizer = Callable[[str, Sequence[EngineAnswer]], Awaitable[str] | str]


def _default_url_for(provider: str) -> str | None:
    if provider == "ollama":
        raw = os.environ.get("OLLAMA_HOST", "").strip()
        if not raw:
            return "http://127.0.0.1:11434"
        return raw if "://" in raw else f"http://{raw}"
    return _VENDOR_DEFAULT_URLS.get(provider)


def classify_destination_locality(
    provider: str,
    *,
    config: Any | None = None,
) -> Locality:
    """Classify the real network destination of ``provider`` as ``local`` or ``remote``.

    Inspects the effective endpoint (team proxy, ``base_url`` override,
    ``OLLAMA_HOST``, or vendor default). Fails closed to ``remote`` whenever
    no loopback/local destination can be proved.
    """
    pid = (provider or "").strip().lower()
    if not pid:
        return "remote"
    vendor_default = _default_url_for(pid)
    try:
        resolved = cfg.resolve_provider_endpoint(
            pid,
            vendor_default_base_url=vendor_default,
            config=config,
        )
        effective_url = (resolved.base_url or "").strip()
    except Exception as exc:  # noqa: BLE001 # broad-except: fail closed to remote when config cannot be read
        log.debug("fanout: endpoint resolution failed for %s (%s); treating as remote", pid, exc)
        effective_url = (vendor_default or "").strip()
    if not effective_url:
        return "remote"
    return "local" if host_kind(effective_url) == "local" else "remote"


def _validate_inputs(
    prompt: str,
    targets: Sequence[FanOutTarget],
    timeout_s: float,
) -> tuple[str, list[FanOutTarget], float]:
    cleaned_prompt = (prompt or "").strip()
    if not cleaned_prompt:
        raise ValueError("Prompt must not be empty.")
    if len(cleaned_prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"Prompt exceeds maximum length of {MAX_PROMPT_CHARS} characters.")
    if not (MIN_ENGINES <= len(targets) <= MAX_ENGINES):
        raise ValueError(
            f"Fan-out requires between {MIN_ENGINES} and {MAX_ENGINES} targets "
            f"(got {len(targets)})."
        )
    if not (MIN_TIMEOUT_S <= timeout_s <= MAX_TIMEOUT_S):
        raise ValueError(
            f"timeout_s must be between {MIN_TIMEOUT_S} and {MAX_TIMEOUT_S} seconds."
        )
    normalized: list[FanOutTarget] = []
    for target in targets:
        pid = (target.provider or "").strip().lower()
        if not pid:
            raise ValueError("Every fan-out target must specify a non-empty provider.")
        model = (target.model or "").strip() or None
        normalized.append(FanOutTarget(provider=pid, model=model, label=target.label))
    return cleaned_prompt, normalized, float(timeout_s)


def _extract_response_text(response: Any) -> str:
    if isinstance(response, str):
        return response.strip()
    for attr in ("text", "content"):
        val = getattr(response, attr, None)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return str(response or "").strip()


async def _default_engine_caller(
    target: FanOutTarget,
    prompt: str,
    *,
    brain_manager: Any | None = None,
) -> str:
    """Invoke a single ``(provider, model)`` via ``BrainManager`` without mutating state."""
    from dodaios.core import runtime_refs

    mgr = brain_manager if brain_manager is not None else runtime_refs.get_brain_manager()
    if mgr is None:
        raise RuntimeError("BrainManager is not available.")

    registry = getattr(mgr, "_registry", None)
    if registry is None:
        raise RuntimeError("Brain provider registry is unavailable.")

    kwargs: dict[str, Any] = {}
    if target.model:
        kwargs["model"] = target.model
    try:
        brain = registry.instantiate(target.provider, **kwargs)
    except TypeError as exc:
        log.debug(
            "fanout: provider %s rejected model kwarg (%s); retrying default",
            target.provider,
            exc,
        )
        brain = registry.instantiate(target.provider)

    request = BrainRequest(
        messages=(BrainMessage(role="user", content=prompt),),
        system_prompt="Answer concisely and directly.",
    )
    response = await brain.generate(request)
    return _extract_response_text(response)


def build_comparison_summary(answers: Sequence[EngineAnswer]) -> str:
    """Build a deterministic, zero-cost comparison summary across engine answers."""
    ok = [a for a in answers if a.status == "ok"]
    blocked = [a for a in answers if a.status == "blocked"]
    failed = [a for a in answers if a.status in ("timeout", "error")]
    lines = [
        f"Completed {len(ok)}/{len(answers)} engines "
        f"({len(blocked)} blocked, {len(failed)} failed/timed out)."
    ]
    if ok:
        fastest = min(ok, key=lambda a: a.duration_ms)
        lines.append(f"Fastest responder: {fastest.label} ({fastest.duration_ms} ms).")
        for ans in ok:
            snippet = " ".join(ans.text.split())
            preview = snippet[:160] + ("..." if len(snippet) > 160 else "")
            lines.append(f"- {ans.label} ({ans.locality}, {ans.duration_ms} ms): {preview}")
    for ans in blocked:
        lines.append(f"- {ans.label} (blocked): {ans.error or 'blocked by local_only gate'}")
    for ans in failed:
        lines.append(f"- {ans.label} ({ans.status}): {ans.error or ans.status}")
    return "\n".join(lines)


async def _run_one_engine(
    target: FanOutTarget,
    prompt: str,
    *,
    locality: Locality,
    timeout_s: float,
    caller: EngineCaller,
) -> EngineAnswer:
    started = time.monotonic()
    model_str = target.model or ""
    try:
        text = await asyncio.wait_for(caller(target, prompt), timeout=timeout_s)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return EngineAnswer(
            provider=target.provider,
            model=model_str,
            label=target.display_label,
            status="ok",
            locality=locality,
            text=str(text or "").strip(),
            duration_ms=elapsed_ms,
        )
    except TimeoutError:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        log.warning("fanout: engine %s timed out after %.1fs", target.display_label, timeout_s)
        return EngineAnswer(
            provider=target.provider,
            model=model_str,
            label=target.display_label,
            status="timeout",
            locality=locality,
            error=f"Engine timed out after {timeout_s:g}s.",
            duration_ms=elapsed_ms,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 # broad-except: isolate per-engine failures in fan-out
        elapsed_ms = int((time.monotonic() - started) * 1000)
        log.warning("fanout: engine %s failed (%s)", target.display_label, type(exc).__name__)
        return EngineAnswer(
            provider=target.provider,
            model=model_str,
            label=target.display_label,
            status="error",
            locality=locality,
            error=f"{type(exc).__name__}: {exc}",
            duration_ms=elapsed_ms,
        )


async def run_fanout(
    prompt: str,
    targets: Sequence[FanOutTarget],
    *,
    local_only: bool = False,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    synthesize: bool = True,
    config: Any | None = None,
    brain_manager: Any | None = None,
    engine_caller: EngineCaller | None = None,
    synthesizer: SummarySynthesizer | None = None,
) -> FanOutResult:
    """Query 2-4 engines concurrently and return structured answers + optional summary."""
    cleaned_prompt, normalized_targets, bounded_timeout = _validate_inputs(
        prompt, targets, timeout_s
    )
    started = time.monotonic()
    caller: EngineCaller = (
        engine_caller
        if engine_caller is not None
        else (lambda tgt, text: _default_engine_caller(tgt, text, brain_manager=brain_manager))
    )

    results: list[EngineAnswer | None] = [None] * len(normalized_targets)
    tasks: list[tuple[int, asyncio.Task[EngineAnswer]]] = []

    for idx, target in enumerate(normalized_targets):
        locality = classify_destination_locality(target.provider, config=config)
        if local_only and locality != "local":
            results[idx] = EngineAnswer(
                provider=target.provider,
                model=target.model or "",
                label=target.display_label,
                status="blocked",
                locality=locality,
                error="Blocked by local_only privacy gate: destination is remote.",
                duration_ms=0,
            )
            continue
        task = asyncio.create_task(
            _run_one_engine(
                target,
                cleaned_prompt,
                locality=locality,
                timeout_s=bounded_timeout,
                caller=caller,
            ),
            name=f"brain-fanout-{idx}-{target.provider}",
        )
        tasks.append((idx, task))

    try:
        if tasks:
            gathered = await asyncio.gather(*(t for _, t in tasks))
            for (idx, _), answer in zip(tasks, gathered, strict=True):
                results[idx] = answer
    finally:
        pending = [t for _, t in tasks if not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    answers = tuple(a for a in results if a is not None)
    summary: str | None = None
    if synthesize:
        if synthesizer is not None:
            maybe = synthesizer(cleaned_prompt, answers)
            summary = await maybe if asyncio.iscoroutine(maybe) else str(maybe)
        else:
            summary = build_comparison_summary(answers)

    return FanOutResult(
        prompt=cleaned_prompt,
        local_only=local_only,
        answers=answers,
        summary=summary,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "MAX_ENGINES",
    "MAX_PROMPT_CHARS",
    "MAX_TIMEOUT_S",
    "MIN_ENGINES",
    "MIN_TIMEOUT_S",
    "EngineAnswer",
    "FanOutResult",
    "FanOutTarget",
    "build_comparison_summary",
    "classify_destination_locality",
    "run_fanout",
]
