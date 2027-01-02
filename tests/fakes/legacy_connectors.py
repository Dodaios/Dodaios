"""Historical built-ins from the catalog before 05613241ee, for compatibility tests."""

import json
from pathlib import Path

from dodaios.marketplace.catalog import PluginSpec


def legacy_plugin(plugin_id: str) -> PluginSpec:
    path = Path(__file__).resolve().parents[1] / "fixtures" / "legacy_connector_specs.json"
    return PluginSpec.model_validate(json.loads(path.read_text(encoding="utf-8"))[plugin_id])
