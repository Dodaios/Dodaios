"""``[google]``: how Google models are reached and what a subscription call uses.

The saved selection lives here, in core, because ``JarvisConfig.google`` holds
it; ``core.google_access`` reads and writes the call choices.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class GoogleAuthConfig(BaseModel):
    """Google credential routing: AI Studio vs Vertex express mode (``core.google_genai``).

    Newer AI Studio keys also start with ``AQ.``, so ``auto`` probes an ambiguous key once per
    process; ``always``/``never`` force the route. The ``vertex_*`` fields are the FULL Vertex
    path (a Cloud project, ADC); it excludes express mode (``genai.Client`` refuses ``api_key``
    with ``project``), so a ``vertex_project`` selects it and empty keeps the express key.
    """
    model_config = ConfigDict(extra="allow")

    live_access: Literal["api_key", "subscription"] = "api_key"
    #: Subscription calls run in Google's own client (``core.google_access.call_options``):
    #: its voice ("" = the client's own), talking over the answer (needs headphones), the
    #: speaking speed, the model that thinks and uses tools ("" = the quickest), extra rules.
    live_voice: str = ""
    live_interruptions: bool = False
    live_speed: float = 1.0
    live_thinking_model: str = ""
    live_instructions: str = ""
    vertex_mode: Literal["auto", "always", "never"] = "auto"
    vertex_project: str | None = None
    vertex_location: str = "global"
    #: Region for the Live socket (``global`` opens none). Empty = ``vertex_location`` if a region.
    vertex_realtime_location: str | None = None
    #: Service-account JSON (exported as ``GOOGLE_APPLICATION_CREDENTIALS``); None = ambient ADC.
    service_account_path: str | None = None
