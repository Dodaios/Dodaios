"""Check subscription binding and launch without starting a model turn."""

import threading
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import speed_access as access
from dodaios.agent_chat.runner_cli.base import CliUnavailable
from dodaios.agent_chat.speed import codex_speeds, normalize_speed


def test_only_advertised_tiers_on_the_signed_in_plan() -> None:
    tiers = codex_speeds(
        {
            "serviceTiers": [
                {"id": name}
                for name in ("priority", "priority", "ultrafast", "cheap", "fast", "high")
            ]
        }
    )
    row = {"id": "m", "speeds": tiers}
    assert not access._codex([row], "m")
    for kind, plan in [("apiKey", "pro"), ("chatgpt", "unknown"), ("chatgpt", "free")]:
        row["account"] = {"type": kind, "planType": plan, "email": "a"}
        assert not access._codex([row], "m")
    row["account"] = {"type": "chatgpt", "planType": "pro", "email": "a"}
    assert not access._codex([row], "other")
    choices = access._codex([row], "m")
    assert [t["label"] for t in choices] == ["Fast", "Ultra Fast"]
    assert all(normalize_speed(t["id"]) == t["id"] for t in choices)
    row["account"]["email"] = "b"
    assert choices != access._codex([row], "m")


def test_extra_requires_positive_handshake() -> None:
    data = {
        "account": {"apiProvider": "firstParty", "subscriptionType": "Max", "email": "a"},
        "models": [{"resolvedModel": "m", "supportsFastMode": True}],
    }
    assert not access._claude(data, "m")
    data["fast_mode_state"] = "on"
    assert access._claude(data, "m")[0]["cost"] == "extra"
    assert not access._claude(data, "other")
    data["fast_mode_disabled_reason"] = "blocked"
    assert not access._claude(data, "m")


@pytest.mark.parametrize(
    ("runner", "tier", "flag"),
    [
        ("codex-cli", "ultrafast", 'service_tier="ultrafast"'),
        ("codex-cli", "priority", 'service_tier="priority"'),
        ("claude-cli", "fast", "--fast-mode"),
        ("grok-cli", "build-fast", "grok-4.7-build-fast"),
    ],
)
async def test_recheck_before_launch(monkeypatch, runner, tier, flag):
    choice = access._choice("m", tier, ["account"])
    plan = SimpleNamespace(argv=["cli", "-m", "m", "-"], env={})

    async def lookup(r, model, env):
        assert r == runner and model == "m" and env is plan.env
        return [choice]

    monkeypatch.setattr(access, "available", lookup)
    for stale in (tier, access._choice("m", tier, ["other"])["id"]):
        with pytest.raises(CliUnavailable):
            await access.check_speed(plan, runner, "m", stale)
        assert plan.argv == ["cli", "-m", "m", "-"]
    from dodaios.agent_chat.speed import apply_speed

    selected = await access.check_speed(plan, runner, "m", choice["id"])
    apply_speed(plan.argv, runner, selected)
    assert flag in plan.argv
    if runner == "codex-cli":
        assert plan.argv[-1] == "-"


async def test_no_inference_from_names_or_keys():
    for runner in (
        "cursor-cli",
        "opencode-cli",
        "kimi-cli",
        "glm-cli",
        "agy-cli",
        "dsh-cli",
        "devin-cli",
        "acp",
        "api",
        "brain",
    ):
        assert not await access.available(runner, "fast", {})
    assert not await access.available("codex-cli", "m", {"OPENAI_API_KEY": "test"})


def test_explicit_downgrade_is_not_a_success():
    assert access.speed_rejected(
        "claude-cli",
        {"request_id": "jarvis-init", "response": {"response": {"fast_mode_state": "off"}}},
        "fast.scope",
    )
    assert access.speed_rejected(
        "codex-cli", {"type": "turn.completed", "service_tier": "default"}, "priority.scope"
    )
    assert not access.speed_rejected(
        "codex-cli", {"type": "item.completed", "service_tier": "default"}, "priority.scope"
    )


@pytest.mark.parametrize("runner", ["api", "brain", "acp", "glm-cli"])
def test_a_changed_runner_cannot_bill_an_api_instead(runner):
    access.require_speed_runner(runner, "")
    with pytest.raises(ValueError, match="standard speed"):
        access.require_speed_runner(runner, "fast.scope")


async def test_speed_discovery_resolves_the_executable_off_loop(monkeypatch):
    from dodaios.agent_chat import runner_cli

    serving_thread = threading.get_ident()
    calls = []

    def resolve():
        assert threading.get_ident() != serving_thread
        return ["program"]

    async def models(argv, env, cwd, *, subscription):
        assert threading.get_ident() == serving_thread
        calls.append((argv, subscription))
        return []

    monkeypatch.setattr(runner_cli, "codex_argv_prefix", resolve)
    monkeypatch.setattr(access, "_codex_models", models)
    assert await access.available("codex-cli", "m", {}) == []
    assert calls == [(["program"], True)]
