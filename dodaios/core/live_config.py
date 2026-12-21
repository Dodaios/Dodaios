"""Explicit, secret-free GPT-Live setup and model selection.

The saved selection lives here, in core, because ``JarvisConfig.live`` holds it.
The session text itself (prompt rules, tool wiring) is built by
``dodaios.live.config.build_session_config``, so loading the config does not
load the live prompt rules.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

# The existing model picker saves one string per billing mode. An explicit
# automatic pair carries the two concrete, account-listed minimum versions.
# Fixed ids keep their old meaning, including profiles saved before this option.
AUTO_PAIR = "auto:"
SUBSCRIPTION_LIVE: Final = "gpt-live-1.1-codex"
LEGACY_SUBSCRIPTION_LIVE: Final = "gpt-live-1-codex"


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
    subscription_model: Literal["gpt-live-1-codex", "gpt-live-1.1-codex"] = LEGACY_SUBSCRIPTION_LIVE
    subscription_backend_model: str = ""
    subscription_reasoning_effort: str = "medium"
    subscription_speed: Literal["standard", "fast"] = "standard"

    @property
    def provider_id(self) -> str:
        if self.auth_mode == "chatgpt_subscription":
            return "openai-live-subscription"
        return "openai-live"

    @property
    def thinking_choice(self) -> str:
        if self.auth_mode == "chatgpt_subscription":
            return self.subscription_backend_model
        return self.backend_model

    def for_session(self) -> LiveConfig:
        """Resolve the concrete ids stored in the profile for settings and validation.

        The factory applies a newer eligible pair to a call-local copy. Keep
        this idempotent because the subscription also uses it for tool turns.
        """
        subscription = self.auth_mode == "chatgpt_subscription"
        voice_model = self.subscription_model if subscription else self.model
        backend = self.thinking_choice
        if backend.startswith(AUTO_PAIR):
            voice_model, _, backend = backend.removeprefix(AUTO_PAIR).partition("+")
            if subscription:
                valid = voice_model == SUBSCRIPTION_LIVE
            else:
                valid = voice_model.startswith("gpt-live-") and not voice_model.endswith("-codex")
            if not valid or not backend.startswith("gpt-"):
                backend = ""
        update = {"model": voice_model, "backend_model": backend}
        if subscription:
            update.update(
                voice=self.subscription_voice,
                subscription_backend_model=backend,
                subscription_model=voice_model,
                reasoning_effort=self.subscription_reasoning_effort,
            )
        return self.model_copy(update=update)


#: Every ``JARVIS__LIVE__*`` env key mirrored by the drift guard from ``[live]``.
#: Derived directly from ``LiveConfig`` so future fields cannot drift out of sync.
LIVE_PERSISTED_ENV_KEYS: tuple[str, ...] = tuple(
    f"JARVIS__LIVE__{field_name.upper()}" for field_name in LiveConfig.model_fields
)
