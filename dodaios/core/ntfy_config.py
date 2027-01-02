"""``[ntfy]`` — opt-in push notifications for long-running turns."""

from __future__ import annotations

from pydantic import BaseModel


class NtfyConfig(BaseModel):
    """``[ntfy]`` — opt-in push notifications for long-running turns."""

    enabled: bool = False
    topic_url: str = ""
    min_duration_s: float = 30.0
