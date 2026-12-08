"""Default-Plugin-Implementierungen. Registriert via pyproject.toml entry_points."""

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__all__ = [
    "build_tts_from_config",
    "provider_runs_on_device",
]

if TYPE_CHECKING:
    from dodaios.plugins.stt import provider_runs_on_device
    from dodaios.plugins.tts import build_tts_from_config

_LAZY: dict[str, str] = {
    "build_tts_from_config": "tts",
    "provider_runs_on_device": "stt",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
