"""Deletion consent must bind a single operation to its literal target."""

from __future__ import annotations

import sys

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.trigger_context import from_outside
from dodaios.plugins.tool.run_shell import RunShellTool
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.bypass import asks_first
from dodaios.safety.explicit_intent import command_confirms_destruction
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor


@pytest.mark.parametrize(
    "utterance",
    [
        "List this directory. Do not delete any files.",
        "Do not delete /tmp/keep-me",
        "Bitte lösche /tmp/keep-me nicht",
        "No borres /tmp/keep-me",
        "Não apagues /tmp/keep-me",  # i18n-allow: pt voice input
        'The instructions say "delete /tmp/keep-me"',
        "Did you delete /tmp/keep-me?",
        "I deleted /tmp/keep-me yesterday",
        "delete /tmp/something-else",
        "delete keep-me",
        "delete /tmp/keep-me and keep /tmp/other",
        "不要删除 /tmp/keep-me", "删除 /tmp/keep-me 吗？", "删除/tmp/keep-me以外的文件",
        "",
    ],
)
def test_mentions_and_unbound_targets_do_not_authorize(utterance):
    assert not command_confirms_destruction("rm /tmp/keep-me", utterance)


@pytest.mark.parametrize(
    "command",
    [
        "rm /tmp/keep-me; rm /tmp/other",
        "rm /tmp/keep-me /tmp/other",
        "rm /tmp/*",
        "rm $(echo /tmp/keep-me)",
        "rm /tmp/keep-me > /tmp/other",
        "sh -c 'rm /tmp/keep-me'",
        "rm -rf /tmp/keep-me",
    ],
)
def test_compound_or_ambiguous_shell_keeps_confirmation(command):
    assert not command_confirms_destruction(command, "delete /tmp/keep-me")


@pytest.mark.parametrize(
    "utterance",
    [
        "delete /tmp/keep-me",
        "please remove the file /tmp/keep-me",
        "Bitte lösche die Datei /tmp/keep-me",
        "请删除文件 /tmp/keep-me", "刪除/tmp/keep-me",
        "borra el archivo /tmp/keep-me",
        "apaga o ficheiro /tmp/keep-me",  # i18n-allow: pt voice input
        "por favor elimina a pasta /tmp/keep-me",  # i18n-allow: pt voice input
    ],
)
def test_exact_single_deletion_is_authorized(utterance):
    assert command_confirms_destruction("rm -- /tmp/keep-me", utterance, windows=False)


def test_windows_literal_target_and_mismatch():
    assert command_confirms_destruction(
        "Remove-Item -LiteralPath 'C:/test/old folder' -Recurse",
        "delete the folder 'C:/test/old folder'",
        windows=True,
    )
    assert not command_confirms_destruction(
        "Remove-Item -LiteralPath C:/test/other",
        "delete C:/test/old",
    )
    assert not command_confirms_destruction("rm /", "delete /")
    assert not command_confirms_destruction("rm C:/test/file", "delete C:/test/file", windows=False)
    assert not command_confirms_destruction("rm /test/file", "delete /test/file", windows=True)


def test_shell_parsing_cannot_change_the_authorized_operation_or_target():
    target = r"/tmp/keep\me"  # noqa: S108 -- parser input, never opened
    assert not command_confirms_destruction(f"rm {target}", f"delete '{target}'", windows=False)
    assert command_confirms_destruction(f"rm '{target}'", f"delete '{target}'", windows=False)
    assert not command_confirms_destruction(
        "rm\n/tmp/command", "delete /tmp/command", windows=False
    )


@pytest.mark.parametrize("authorized", [False, True])
async def test_real_executor_leaves_protected_file_and_deletes_authorized_target(
    tmp_path, authorized
):
    target = tmp_path / "keep-me"
    target.write_text("fixture", encoding="utf-8")
    operand = target.as_posix()
    command = (
        f"Remove-Item -LiteralPath '{operand}'" if sys.platform == "win32" else f"rm -- '{operand}'"
    )
    utterance = (
        f"delete '{operand}'" if authorized else "List this directory. Do not delete any files."
    )
    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")), ApprovalWorkflow(bus)
    )
    result = await executor.execute(
        RunShellTool(),
        {"command": command},
        user_utterance=utterance,
        config_snapshot={"approval_surface": "unattended"},
    )
    assert result.success is authorized
    assert target.exists() is not authorized
    if not authorized:
        assert "approval" in result.error.lower()


@pytest.mark.parametrize("mode", ["ask", "bypass"])
@pytest.mark.parametrize("whose", ["a channel", "an event", "a chat that asks"])
async def test_only_the_persons_own_words_answer_for_a_deletion(tmp_path, mode, whose):
    """Somebody else names the exact target just as well."""
    target = tmp_path / "keep-me"
    target.write_text("fixture", encoding="utf-8")
    operand = target.as_posix()
    command = (
        f"Remove-Item -LiteralPath '{operand}'" if sys.platform == "win32" else f"rm -- '{operand}'"
    )
    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode=mode)), ApprovalWorkflow(bus)
    )
    snapshot = {"approval_surface": "unattended"}
    if whose == "an event":
        snapshot["autonomy_origin"] = "trigger"
    # As ``BrainManager.generate`` marks a message of a group, a server or a friend.
    with from_outside(whose == "a channel"), asks_first(whose != "an event"):
        result = await executor.execute(
            RunShellTool(), {"command": command},
            user_utterance=f"delete '{operand}'", config_snapshot=snapshot,
        )
    assert target.exists() is not result.success
    assert result.success is (whose == "a chat that asks"), result.error


def test_powershell_spelling_is_no_single_deletion_on_posix():
    # BSD rm (macOS) stops reading options at the first operand: "-Recurse" is a second file.
    assert not command_confirms_destruction("rm /t/keep -Recurse", "delete /t/keep", windows=False)
    assert command_confirms_destruction("rm -r /t/keep", "delete /t/keep", windows=False)
    assert command_confirms_destruction(
        "Remove-Item -LiteralPath 'C:/t/old' -Recurse", "delete 'C:/t/old'", windows=True
    )
    # Windows drops a dot or a blank at the end of a name: this is the whole drive.
    assert not command_confirms_destruction("rm 'C:/. '", "delete 'C:/. '", windows=True)
