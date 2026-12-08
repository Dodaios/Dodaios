"""Folio asks the Slack plugin only whether it is connected, never for its token."""

from __future__ import annotations

import pytest

from dodaios.folio import signals
from dodaios.plugins.tool import slack_rest


class _Search:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def search_messages(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        return {"messages": [{"text": "ship it", "user_name": "Ada", "channel": "dev"}]}


@pytest.mark.parametrize(
    ("token", "connected"), [(None, False), ("", False), ("stored-value", True)]
)
def test_is_connected_answers_only_yes_or_no(
    monkeypatch: pytest.MonkeyPatch, token: str | None, connected: bool
) -> None:
    monkeypatch.setattr(slack_rest, "_default_token_provider", lambda: token)
    assert slack_rest.is_connected() is connected


@pytest.mark.parametrize("token", [None, "", "stored-value"])
async def test_team_talk_searches_only_when_slack_is_connected(
    monkeypatch: pytest.MonkeyPatch, token: str | None
) -> None:
    fake = _Search()
    monkeypatch.setattr(slack_rest, "_default_token_provider", lambda: token)
    monkeypatch.setattr(slack_rest, "SlackRestTool", lambda: fake)
    lines = await signals.team_talk("Project")
    assert lines == (["Ada in #dev: ship it"] if token else [])
    assert len(fake.calls) == (1 if token else 0)


async def test_team_talk_without_a_readable_token_store_returns_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> str | None:
        raise RuntimeError("the store cannot be read")

    fake = _Search()
    monkeypatch.setattr(slack_rest, "_default_token_provider", broken)
    monkeypatch.setattr(slack_rest, "SlackRestTool", lambda: fake)
    assert await signals.team_talk("Project") == []
    assert fake.calls == []
