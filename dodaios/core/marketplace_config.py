"""``[marketplace]`` configuration model (hosted callback, community index, read-only plugins)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class MarketplaceConfig(BaseModel):
    """Marketplace OAuth: a hosted callback base (headless VPS); empty = loopback."""

    public_callback_base_url: str = ""
    # Community index (public registry by default); empty disables the community section.
    community_index_url: str = "https://dodaios.github.io/marketplace/index.json"
    # Publish endpoint; empty hides Publish (the hosted endpoint was retired).
    publish_endpoint: str = ""
    # Registry repo for Publish without an endpoint: an issue opened as the signed-in user
    # (docs/marketplace/agent-templates.md).
    publish_registry_repo: str = "Dodaios/marketplace"
    publish_github_client_id: str = "Iv23li1YcX62KJO67whO"
    # Plugins configured for read-only OAuth scopes and local write blocking
    # (dodaios/marketplace/read_only.py).
    read_only_plugins: list[str] = Field(default_factory=list)
    model_config = ConfigDict(extra="allow")
