"""OpenAI mini-model provider adapter for the Pre-Thinking-Ack Flash-Brain.

Uses the official ``openai.AsyncOpenAI`` client and a small/fast model
(gpt-5-mini by default) for a single chat-completion call.
"""
from __future__ import annotations

import logging
from typing import Any

from dodaios.core.ack_brain_config import OpenAIAckProviderConfig
from dodaios.core import config as cfg

log = logging.getLogger(__name__)


_UNSUPPORTED_MARKERS = (
    "unsupported_parameter",
    "unsupported_value",
    "unsupported parameter",
    "unsupported value",
    "does not support",
    "not supported",
)

# Remember rejected optional kwargs per (base_url, model) so subsequent ack
# calls do not repeat HTTP 400 round-trips on reasoning / gpt-5* models.
_PARAM_ADAPTATION_CACHE: dict[tuple[str, str], set[str]] = {}


def _api_error_info(exc: Exception) -> tuple[str, str, str]:
    param = str(getattr(exc, "param", "") or "").strip().lower()
    code = str(getattr(exc, "code", "") or "").strip().lower()
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            param = str(err.get("param") or param).strip().lower()
            code = str(err.get("code") or code).strip().lower()
    return param, code, str(exc).lower()


def _param_rejected(exc: Exception, name: str) -> tuple[bool, bool, str]:
    """Return ``(matched, structured, code)`` when ``exc`` rejects ``name``."""
    param, code, msg = _api_error_info(exc)
    unsupported = code in {"unsupported_parameter", "unsupported_value"} or any(
        m in msg for m in _UNSUPPORTED_MARKERS
    )
    if not unsupported:
        return False, False, code
    if param:
        return param == name, param == name, code
    return name in msg, False, code


def _apply_cached(kwargs: dict[str, Any], cached: set[str]) -> tuple[dict[str, Any], set[str]]:
    out = dict(kwargs)
    applied: set[str] = set()
    if "max_tokens" in cached and "max_tokens" in out:
        out["max_completion_tokens"] = out.pop("max_tokens")
        applied.add("max_tokens")
    if "temperature" in cached and "temperature" in out:
        out.pop("temperature", None)
        applied.add("temperature")
    return out, applied


async def _create_ack_completion(client: Any, kwargs: dict[str, Any]) -> Any:
    """Create a chat completion, adapting max_tokens/temperature on 400 rejection."""
    key = (str(getattr(client, "base_url", "") or ""), str(kwargs.get("model", "") or ""))
    current, adapted = _apply_cached(kwargs, _PARAM_ADAPTATION_CACHE.get(key, set()))
    while True:
        try:
            return await client.chat.completions.create(**current)
        except TypeError:
            raise
        except Exception as exc:  # noqa: BLE001  # broad-except: inspect API rejection, adapt, or re-raise
            msg = str(exc).lower()
            if "max_tokens" in current and "max_tokens" not in adapted:
                matched, structured, _ = _param_rejected(exc, "max_tokens")
                if "max_completion_tokens" in msg or matched:
                    current = dict(current)
                    current["max_completion_tokens"] = current.pop("max_tokens")
                    adapted.add("max_tokens")
                    if structured or "max_completion_tokens" in msg:
                        _PARAM_ADAPTATION_CACHE.setdefault(key, set()).add("max_tokens")
                    log.info(
                        "OpenAI ack rejected 'max_tokens' — retrying with 'max_completion_tokens'."
                    )
                    continue
            if "temperature" in current and "temperature" not in adapted:
                matched, structured, code = _param_rejected(exc, "temperature")
                if matched:
                    current = dict(current)
                    current.pop("temperature", None)
                    adapted.add("temperature")
                    if structured and (
                        code == "unsupported_parameter" or "only the default" in msg
                    ):
                        _PARAM_ADAPTATION_CACHE.setdefault(key, set()).add("temperature")
                    log.info("OpenAI ack rejected 'temperature' — retrying without it.")
                    continue
            raise


class OpenAIMiniAck:
    """Single-shot OpenAI mini-model adapter for the AckGenerator.

    Lazy auth: key resolved on first ``run()`` call. Uses the standard
    openai-python AsyncOpenAI client; same model is reachable via the
    existing dodaios.plugins.brain.openai plugin.
    """

    def __init__(self, config: OpenAIAckProviderConfig) -> None:
        self._config = config
        self._client: Any = None

    def _ensure_client(self) -> Any:
        if self._client is None:
            # Configured slot first, family resolver (incl. the Realtime
            # card's scoped key) as last resort — mirrors the Gemini adapter.
            api_key = cfg.get_secret(
                self._config.api_key_secret, env_fallback="OPENAI_API_KEY"
            ) or cfg.get_provider_secret("openai")
            if not api_key:
                raise RuntimeError(
                    f"No OpenAI API key in keyring/env "
                    f"({self._config.api_key_secret} / OPENAI_API_KEY)."
                )
            from openai import AsyncOpenAI
            self._client = AsyncOpenAI(api_key=api_key)
        return self._client

    async def run(
        self,
        utterance: str,
        language: str,
        *,
        persona_prompt: str,
    ) -> str | None:
        try:
            client = self._ensure_client()
            response = await _create_ack_completion(
                client,
                {
                    "model": self._config.model,
                    "messages": [
                        {"role": "system", "content": persona_prompt},
                        {"role": "user", "content": utterance},
                    ],
                    "temperature": self._config.temperature,
                    "max_tokens": self._config.max_output_tokens,
                },
            )
            text = (response.choices[0].message.content or "").strip()
            return text if text else None
        except Exception as exc:
            log.warning("OpenAI Flash-Brain ack failed: %s", exc)
            return None
