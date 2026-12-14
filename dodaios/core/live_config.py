"""Explicit, secret-free GPT-Live setup and model selection.

The saved selection lives here, in core, because ``JarvisConfig.live`` holds it.
The session text itself (prompt rules, tool wiring) is built by
``dodaios.live.config.build_session_config``, so loading the config does not
load the live prompt rules.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LiveConfig(BaseModel):
    """A saved selection, never an implicit opt-in to a billed model."""

    model_config = ConfigDict(extra="forbid")
    model: str = "gpt-live-1"
    voice: str = "gleam"
    backend_model: str = ""
    reasoning_effort: str = "medium"
    web_search: bool = True
    instructions: str = Field(default="", max_length=8000)
    backend_instructions: str = Field(default="", max_length=32000)
    configured: bool = False
    auth_mode: Literal["api_key", "chatgpt_subscription"] = "api_key"
    subscription_account_id: str = Field(default="", max_length=256)
    subscription_voice: str = "cove"
    subscription_backend_model: str = ""
    subscription_reasoning_effort: str = "medium"
    subscription_speed: Literal["standard", "fast"] = "standard"

    @property
    def provider_id(self) -> str:
        if self.auth_mode == "chatgpt_subscription":
            return "openai-live-subscription"
        return "openai-live"

    def for_session(self) -> LiveConfig:
        """Snapshot the selected mode without overwriting the other mode's settings."""
        if self.auth_mode == "api_key":
            return self.model_copy()
        return self.model_copy(
            update={
                "model": "gpt-live-1-codex",
                "voice": self.subscription_voice,
                "backend_model": self.subscription_backend_model,
                "reasoning_effort": self.subscription_reasoning_effort,
            }
        )


#: Every ``JARVIS__LIVE__*`` env key mirrored by the drift guard from ``[live]``.
#: Derived directly from ``LiveConfig`` so future fields cannot drift out of sync.
LIVE_PERSISTED_ENV_KEYS: tuple[str, ...] = tuple(
    f"JARVIS__LIVE__{field_name.upper()}" for field_name in LiveConfig.model_fields
)
