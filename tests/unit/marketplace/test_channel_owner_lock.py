"""Connecting a bot with an owner id leaves that id alone in charge, written to a real config."""

from __future__ import annotations

import importlib

import pytest

from dodaios.channels.telegram_approvals import owner_chat_id
from dodaios.core import config_writer
from dodaios.core.config import load_config


@pytest.fixture(
    params=[("telegram", "pair_on_first_private_message"), ("discord", "pair_on_first_dm")],
    ids=["telegram", "discord"],
)
def bot(tmp_path, monkeypatch, request):
    name, pairing = request.param
    path = tmp_path / "jarvis.toml"
    path.write_text("", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(path))
    module = importlib.import_module(f"dodaios.marketplace.{name}_connect")
    secrets: dict[str, str] = {}
    monkeypatch.setattr(module, "set_secret", lambda k, v: secrets.update({k: v}) or True)
    monkeypatch.setattr(module, "delete_secret", lambda k: secrets.pop(k, None) is not None)

    def state():
        cfg = getattr(load_config().integrations, name)
        return cfg.enabled, cfg.allowed_user_ids, getattr(cfg, pairing)

    return name, module, state, secrets


def test_an_explicit_owner_replaces_everyone_before(bot) -> None:
    name, module, state, _secrets = bot
    connect = getattr(module, f"on_{name}_connected")
    connect("1:A")
    getattr(config_writer, f"add_{name}_allowed_user_id")(999)  # a stranger wrote first
    connect("1:A", 111)
    assert state() == (True, [111], False)

    getattr(module, f"on_{name}_disconnected")()
    connect("2:B", 222)  # another bot, another owner
    assert state() == (True, [222], False)
    if name == "telegram":  # approval requests, with the commands in them, go to the first id
        assert owner_chat_id(load_config()) == 222


@pytest.mark.parametrize("failing_write", [1, 2])
def test_a_failed_connect_never_opens_the_new_bot_to_strangers(
    bot, failing_write, monkeypatch
) -> None:
    name, module, state, secrets = bot
    connect = getattr(module, f"on_{name}_connected")
    connect("1:OLD")  # connected earlier with the owner field left blank, nobody paired yet
    real, calls = config_writer._atomic_write, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == failing_write:
            raise OSError(28, "No space left on device")
        return real(*args, **kwargs)

    monkeypatch.setattr(config_writer, "_atomic_write", flaky)
    with pytest.raises(OSError):
        connect("1:NEW", 111)

    enabled, allowed, pairing = state()
    assert not (enabled and pairing and not allowed and "1:NEW" in secrets.values())


def test_a_token_that_cannot_be_removed_is_reported(bot, monkeypatch) -> None:
    name, module, state, _secrets = bot
    getattr(module, f"on_{name}_connected")("1:A", 111)
    monkeypatch.setattr(module, "delete_secret", lambda _k: False)
    with pytest.raises(RuntimeError, match="credential store"):
        getattr(module, f"on_{name}_disconnected")()
    assert state()[0] is False, "the bot is off all the same"
