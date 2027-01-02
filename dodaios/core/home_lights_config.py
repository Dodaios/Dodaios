"""Explicit, local lighting shortcuts; no model or shell interprets their text."""

from __future__ import annotations

import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def normalize_light_phrase(text: str) -> str:
    """Normalize a whole utterance, without extracting commands from prose."""
    if len(text) > 256 or any(c in text for c in "\n\r?\"'`;<>"):
        return ""
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(folded.strip().rstrip(".!").split())


class LightCommand(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    entity_id: str = Field(pattern=r"^light\.[a-z0-9_]+$")
    action: Literal["on", "off"]


class HomeLightsConfig(BaseModel):
    """Enabling these exact phrases authorizes only their listed light actions."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    commands: dict[str, LightCommand] = Field(default_factory=dict, max_length=128)

    @model_validator(mode="after")
    def unique_phrases(self) -> HomeLightsConfig:
        seen: set[str] = set()
        for phrase in self.commands:
            key = normalize_light_phrase(phrase)
            if not key or key in seen:
                raise ValueError("Light shortcut phrases must be nonempty and unambiguous")
            seen.add(key)
        return self

    def match(self, text: str) -> LightCommand | None:
        if not self.enabled:
            return None
        key = normalize_light_phrase(text)
        if not key:
            return None
        return next(
            (
                command
                for phrase, command in self.commands.items()
                if normalize_light_phrase(phrase) == key
            ),
            None,
        )
