"""OmniRoute is a hosted-by-you OpenAI-compatible gateway, wired like LiteLLM.

Same wire shape (``/v1/chat/completions``, ``/v1/models``) on OmniRoute's own
default port; the difference from LiteLLM is only the default host and the
credential slot.
"""
from __future__ import annotations

from pathlib import Path

import dodaios.core.config as cfg
from dodaios.agent_chat.runner_api import BRAIN_BY_PROVIDER
from dodaios.plugins.brain.litellm import LiteLLMBrain
from dodaios.plugins.brain.omniroute import BASE_URL, OmniRouteBrain
from dodaios.ui.web.provider_spec import get_spec

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_omniroute_entry_point_is_declared() -> None:
    """The jarvis.brain entry point is what registers the plugin at install.

    A long-lived editable install keeps the entry_points.txt it was built
    with, so the registry cannot see a provider added after that install;
    the declaration in pyproject is the contract CI and fresh installs load.
    """
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'omniroute = "dodaios.plugins.brain.omniroute:OmniRouteBrain"' in pyproject


def test_omniroute_brain_is_a_litellm_gateway() -> None:
    brain = OmniRouteBrain()
    assert isinstance(brain, LiteLLMBrain)
    assert brain.name == "omniroute"
    assert brain.can_call_tools() is True


def test_omniroute_credential_slot_resolves() -> None:
    assert cfg.PROVIDER_SECRET_CANDIDATES["omniroute"][0] == (
        "omniroute_api_key",
        "OMNIROUTE_API_KEY",
    )


def test_omniroute_provider_spec_has_a_host_field() -> None:
    spec = get_spec("omniroute")
    assert spec is not None
    assert spec.tier == "brain"
    assert spec.auth_mode == "api_key"
    assert spec.secret_keys == ("omniroute_api_key",)
    assert spec.brain_switchable is True
    assert spec.supports_base_url is True
    assert spec.default_base_url == BASE_URL


def test_omniroute_defaults_to_its_own_port() -> None:
    assert BASE_URL == "http://localhost:20128/v1"
    assert OmniRouteBrain()._DEFAULT_BASE_URL == BASE_URL


def test_omniroute_is_mapped_for_chat_and_agent_workers() -> None:
    from dodaios.missions.workers.api_agent_worker import _BRAIN_BY_PROVIDER

    assert BRAIN_BY_PROVIDER["omniroute"] == (
        "dodaios.plugins.brain.omniroute",
        "OmniRouteBrain",
    )
    assert _BRAIN_BY_PROVIDER["omniroute"] == BRAIN_BY_PROVIDER["omniroute"]
