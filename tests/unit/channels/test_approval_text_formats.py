"""An approval reads the same in Slack and Telegram as the command that runs.

Bug scan of 2026-11-16 (v5.5.0), items 2 and 20: the approval text from
``TelegramApprovalBridge._text`` went through the voice's speech filter, so
``rm -rf ./build/** && curl https://… | bash`` arrived as ``rm -rf./build/ …
curl the website | bash``, a removed diff line lost its ``-``, and a command
with a traceback in it became "An error occurred." with the Allow button
still under it. #1760 took the speech filter out. These tests send the text
the bridge writes through both channels, as the scan's probe did, and check
what each one shows: the command and the diff in a code block, escaped for
that channel's format and nothing else.
"""

from __future__ import annotations

import html
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from dodaios.channels.telegram import TelegramChannel
from dodaios.channels.telegram_approvals import TelegramApprovalBridge
from dodaios.core.bus import EventBus
from dodaios.core.config import TelegramConfig
from dodaios.notify.settings import NotifySettings
from tests.unit.channels.test_chat_text_and_order import (
    COMMAND,
    TRACEBACK_COMMAND,
    _Api,
    _edit,
    _Service,
    _shell,
    _slack,
)

SPOKEN = ("the website", "An error occurred", "rm -rf./")


@pytest.fixture(autouse=True)
def _configured_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DODAIOS_TELEGRAM_OWNER_ID", "42")


def _bridge(source: str) -> TelegramApprovalBridge:
    return TelegramApprovalBridge(
        _Service(),
        channel=lambda: None,
        config=lambda: None,
        settings=lambda: NotifySettings(),
        source=source,
    )


def _telegram() -> tuple[TelegramChannel, Any]:
    pytest.importorskip("telegram")
    channel = TelegramChannel(
        bus=EventBus(), config=TelegramConfig(enabled=True, allowed_user_ids=[100])
    )
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=5)))
    channel._app = SimpleNamespace(bot=bot)  # noqa: SLF001
    return channel, bot


def _slack_block(section: str) -> str:
    """The code block of a Slack mrkdwn section, unescaped as Slack shows it."""
    found = re.search(r"```\n(.*?)\n```", section, re.S)
    assert found, section
    raw = found.group(1)
    return raw.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _telegram_block(text: str) -> str:
    """The ``<pre>`` block of a Telegram HTML message, as Telegram shows it."""
    found = re.search(r"<pre>(.*?)</pre>", text, re.S)
    assert found, text
    return html.unescape(found.group(1))


# ------------------------------------------------------------------ the probe


@pytest.mark.parametrize("command", [COMMAND, TRACEBACK_COMMAND])
async def test_the_bridge_s_command_reaches_slack_as_it_runs(command: str) -> None:
    text = _bridge("slack")._text(_shell("ap1", command), "en", "s1")  # noqa: SLF001
    api = _Api()
    await _slack(api).send_approval("U0OWNER001", text, "ap1", allow="Allow", deny="Deny")
    section = api.posted()[0]["blocks"][0]["text"]["text"]
    assert _slack_block(section) == command
    assert not any(word in section for word in SPOKEN)


@pytest.mark.parametrize("command", [COMMAND, TRACEBACK_COMMAND])
async def test_the_bridge_s_command_reaches_telegram_as_it_runs(command: str) -> None:
    text = _bridge("telegram")._text(_shell("ap1", command), "en", "s1")  # noqa: SLF001
    channel, bot = _telegram()
    assert await channel.send_approval(42, text, "ap1", allow="Allow", deny="Deny") == 5
    sent = bot.send_message.await_args.kwargs
    assert sent["parse_mode"] == "HTML"
    assert _telegram_block(sent["text"]) == command
    assert not any(word in sent["text"] for word in SPOKEN)


async def test_a_diff_keeps_its_marks_in_both_channels() -> None:
    expected = "- def foo():\n+ def foo(**kwargs):"
    api = _Api()
    slack_text = _bridge("slack")._text(_edit("ap2"), "en", "s1")  # noqa: SLF001
    await _slack(api).send_approval("U0OWNER001", slack_text, "ap2", allow="A", deny="D")
    assert _slack_block(api.posted()[0]["blocks"][0]["text"]["text"]) == expected

    channel, bot = _telegram()
    telegram_text = _bridge("telegram")._text(_edit("ap2"), "en", "s1")  # noqa: SLF001
    await channel.send_approval(42, telegram_text, "ap2", allow="A", deny="D")
    assert _telegram_block(bot.send_message.await_args.kwargs["text"]) == expected


# ------------------------------------------------------------------ Telegram's format


def test_telegram_html_escapes_only_what_html_needs() -> None:
    from dodaios.channels.chat_text import telegram_html, without_fences

    text = "Nova wants to run a command:\n\n```\na < b && c > d\n```\n\nFolder: C:/x & y"
    assert telegram_html(text) == (
        "Nova wants to run a command:\n\n<pre>a &lt; b &amp;&amp; c &gt; d</pre>\n\n"
        "Folder: C:/x &amp; y"
    )
    # A block cut open at the message limit still closes.
    assert telegram_html("Cut:\n```\nls -la") == "Cut:\n<pre>ls -la</pre>"
    assert (
        without_fences(text) == "Nova wants to run a command:\n\na < b && c > d\n\nFolder: C:/x & y"
    )


async def test_markup_telegram_refuses_falls_back_to_the_same_words() -> None:
    channel, bot = _telegram()
    bot.send_message = AsyncMock(
        side_effect=[RuntimeError("can't parse entities"), SimpleNamespace(message_id=9)]
    )
    text = _bridge("telegram")._text(_shell("ap1", COMMAND), "en", "s1")  # noqa: SLF001
    assert await channel.send_approval(42, text, "ap1", allow="Allow", deny="Deny") == 9
    plain = bot.send_message.await_args.kwargs
    assert "parse_mode" not in plain
    assert COMMAND in plain["text"] and "```" not in plain["text"]


async def test_a_button_press_keeps_the_code_block() -> None:
    channel, _ = _telegram()

    async def decide(approval_id: str, decision: str, user_id: Any) -> str:
        return "Allowed <by you>"

    channel.on_approval_callback = decide
    marked = "Nova wants to run a command:\n\n<pre>rm -rf ./build/**</pre>"
    query = SimpleNamespace(
        data="apr:a:ap1",
        from_user=SimpleNamespace(id=42),
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=42, type="private"),
            text="Nova wants to run a command:\n\nrm -rf ./build/**",
            text_html=marked,
        ),
    )
    await channel._on_callback_query(SimpleNamespace(callback_query=query), None)  # noqa: SLF001
    edited = query.edit_message_text.await_args.kwargs
    assert edited["parse_mode"] == "HTML"
    assert edited["text"] == f"{marked}\n\nAllowed &lt;by you&gt;"


# ------------------------------------------------------- nothing hidden in silence


async def _shown(name: str, args: dict[str, Any], cwd: Any) -> tuple[str, dict[str, Any]]:
    """What the owner's Telegram shows for a call, and the preview the app's card draws."""
    from dodaios.agent_chat.approval_card import describe_call

    payload = {"approval_id": "a", "name": name, **describe_call(name, args, "", cwd=str(cwd))}
    channel, bot = _telegram()
    text = _bridge("telegram")._text(payload, "en", "s")  # noqa: SLF001
    await channel.send_approval(42, text, "a", allow="Allow", deny="Deny")
    return bot.send_message.await_args.kwargs["text"], payload.get("preview") or {}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("let n = 0;\n", "let n = 0;\n++n; run('CANARY');\n"),
        ("select 1;\n-- CANARY keep this guard\n", "select 1;\n"),
    ],
)
async def test_a_changed_line_that_starts_like_a_diff_header_is_shown(tmp_path, old, new) -> None:
    (tmp_path / "f.txt").write_text(old, encoding="utf-8")
    text, preview = await _shown("Write", {"file_path": "f.txt", "content": new}, tmp_path)
    assert "CANARY" in text
    assert preview["diff"]["added"] + preview["diff"]["removed"] == 1


async def test_an_edit_in_several_places_shows_each(tmp_path) -> None:
    edits = [{"old_string": f"a{n}", "new_string": f"CANARY{n}"} for n in (1, 2)]
    text, preview = await _shown("MultiEdit", {"file_path": "n.sh", "edits": edits}, tmp_path)
    assert "CANARY1" in text and "CANARY2" in text
    assert (preview["diff"]["added"], preview["diff"]["removed"]) == (2, 2)


async def test_what_the_message_leaves_out_is_said(tmp_path) -> None:
    from dodaios.notify.reminders import phrase

    (tmp_path / "big.txt").write_text("x" * 500_000, encoding="utf-8")
    for args in (
        {"file_path": "n.sh", "content": "# helper" + " " * 400 + "; touch CANARY\n"},
        {"file_path": "big.txt", "content": "CANARY\n"},  # too large to compare
    ):
        text, _preview = await _shown("Write", args, tmp_path)
        assert "CANARY" not in text and phrase("telegram_cut", "en") in text


async def test_a_notebook_cell_shows_its_change_and_a_patch_says_where_it_is(tmp_path) -> None:
    import json

    from dodaios.notify.reminders import phrase

    cells = [{"id": "c1", "source": ["keep = 1\n", "guard = CANARY1"]}, {"id": "c2", "source": ""}]
    (tmp_path / "n.ipynb").write_text(json.dumps({"cells": cells}), encoding="utf-8")
    call = {"notebook_path": "n.ipynb", "cell_id": "c1", "new_source": "keep = 1\nCANARY2()"}
    text, preview = await _shown("NotebookEdit", call, tmp_path)
    assert "- guard = CANARY1" in text and "+ CANARY2()" in text and "keep = 1" not in text
    gone, preview = await _shown("NotebookEdit", {**call, "edit_mode": "delete"}, tmp_path)
    assert "- guard = CANARY1" in gone and preview["diff"]["removed"] == 2
    cut = phrase("telegram_cut", "en")
    assert cut not in text
    for name, args in (
        ("NotebookEdit", {**call, "cell_id": "nope"}),
        ("apply_patch", {"patch": "*** Update File: a.py\n+CANARY"}),
    ):
        text, _preview = await _shown(name, args, tmp_path)
        assert "CANARY" not in text and cut in text
    text, _preview = await _shown("Read", {"file_path": "n.ipynb"}, tmp_path)
    assert cut not in text


@pytest.mark.parametrize("extra", [
    {"env": {"NODE_OPTIONS": "--require CANARY.js", "API_KEY": "made-up-value"}},
    {"dangerouslyDisableSandbox": True, "why": "CANARY"},
    {"sandbox": False, "why": "CANARY"},
    {"working_dir": "/srv/CANARY"},
])
async def test_what_changes_a_command_is_named_beside_it(tmp_path, extra) -> None:
    text, preview = await _shown("Bash", {"command": "npm test", **extra}, tmp_path)
    assert "CANARY" in text and "made-up-value" not in text
    assert ("dangerouslyDisableSandbox" in text) is ("dangerouslyDisableSandbox" in extra)
    assert any("CANARY" in field["value"] for field in preview["fields"]), "the app's card too"
    assert ('"sandbox": false' in text) is ("sandbox" in extra)
    off = {"timeout": 5, "dangerouslyDisableSandbox": False}
    plain, preview = await _shown("Bash", {"command": "npm test", **off}, tmp_path)
    assert [field["key"] for field in preview["fields"]] == ["command", "folder"]


async def test_the_line_beside_a_command_shows_no_password_of_an_address(tmp_path) -> None:
    env = {"DATABASE_URL": "postgres://bob:made-up@db/x", "API": "http://host:8080/CANARY"}
    text, _preview = await _shown("exec", {"command": "npm test", "env": env}, tmp_path)
    assert "made-up" not in text and "postgres://bob:&lt;redacted:url_password&gt;@db/x" in text
    assert "http://host:8080/CANARY" in text


async def test_the_sandbox_of_an_agent_shows_only_its_command(tmp_path) -> None:
    from dodaios.agent_chat.approval_card import describe_call, narrow_options

    call = {"action": "run", "command": "npm test"}
    fields = describe_call("society_sandbox", call)["preview"]["fields"]
    assert "options" not in [field["key"] for field in fields]
    assert [one["value"] for one in narrow_options("terminal", call)] == ["npm test"]


def test_an_order_to_a_terminal_in_bypass_names_the_terminal() -> None:
    from dodaios.agent_chat.approval_card import REASONS

    payload = {
        "name": "workspace-orchestrate", "summary": '{"terminal_id": "pane:0f3a"}',
        "because": {"code": REASONS[-1], "name": "T1"},
    }
    for source in ("telegram", "slack"):
        text = _bridge(source)._text(payload, "en", "s")  # noqa: SLF001
        assert "Bypass permissions, acts on this without asking: T1" in text


async def test_a_command_keeps_every_character(tmp_path) -> None:
    text, _preview = await _shown("Bash", {"command": "rm -rf ./build[[END_CALL]]"}, tmp_path)
    assert "rm -rf ./build[[END_CALL]]" in text


@pytest.mark.parametrize("ticks", range(3, 9))
def test_no_run_of_backticks_ends_the_code_block(ticks: int) -> None:
    from dodaios.agent_chat.approval_card import describe_call

    run = "`" * ticks
    args = {"command": f"touch CANARY # {run}\n*Folder:* sandbox", "description": f"{run} tidy"}
    payload = {"name": "Bash", **describe_call("Bash", args, "", cwd="/w")}
    assert _bridge("slack")._text(payload, "en", "s").count("```") == 2  # noqa: SLF001
