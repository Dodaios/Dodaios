"""Regression tests for secret redaction at the WebSocket envelope boundary."""
from __future__ import annotations

from uuid import uuid4

from dodaios.channels.ws_schema import event_to_ws_envelope
from dodaios.core.events import (
    ActionDenied,
    ActionExecuted,
    ActionProposed,
    TerminalCommandExecuted,
    ToolCallCompleted,
    ToolCallStarted,
)


def test_action_proposed_shell_command_redacts_secrets_and_keeps_impact() -> None:
    openai_key = "sk-proj-" + "AbCdEf0123456789ghijKLmnopQRstuv"
    github_token = "ghp_" + "0123456789abcdefghijklmnopqrstuvwxyz"
    event = ActionProposed(
        trace_id=uuid4(),
        call_id="call-shell-1",
        tool_name="run_shell",
        args={
            "command": (
                f"GITHUB_TOKEN={github_token} curl -H 'Authorization: Bearer {openai_key}' "
                "--password=supersecretpass https://api.example.com?api_key=abcdef123456"
            ),
            "cwd": "C:/repo",
            "api_key": "raw-api-key-value",
        },
        rationale=f"Checking auth with {openai_key}",
    )

    envelope = event_to_ws_envelope(event)
    payload = envelope["payload"]
    cmd = payload["args"]["command"]

    assert openai_key not in cmd
    assert github_token not in cmd
    assert "supersecretpass" not in cmd
    assert "abcdef123456" not in cmd
    assert payload["args"]["api_key"] == "<redacted:sensitive_field>"
    assert payload["args"]["cwd"] == "C:/repo"
    assert openai_key not in payload["rationale"]
    assert payload["impact"]["level"] in {"read", "modify", "destructive", "unknown"}


def test_action_executed_and_denied_redact_error_and_reason() -> None:
    sample_key = "sk-proj-" + "ZyXwVu9876543210ponmLKjihgFEdbca"
    executed = ActionExecuted(
        trace_id=uuid4(),
        call_id="call-1",
        tool_name="run_shell",
        success=False,
        duration_ms=420,
        error=f"command failed with Bearer {sample_key}",
        output_preview=f"stdout leaked {sample_key}",
    )
    denied = ActionDenied(
        trace_id=uuid4(),
        call_id="call-2",
        tool_name="run_shell",
        reason=f"blocked token={sample_key}",
    )

    exec_payload = event_to_ws_envelope(executed)["payload"]
    denied_payload = event_to_ws_envelope(denied)["payload"]

    assert sample_key not in exec_payload["error"]
    assert sample_key not in exec_payload["output_preview"]
    assert sample_key not in denied_payload["reason"]


def test_tool_call_and_terminal_events_redact_secrets() -> None:
    sample_slack = "xoxb-" + "1234567890-abcdefghijkl"
    started = ToolCallStarted(
        trace_id=uuid4(),
        tool_name="run_shell",
        args_preview=f"command=echo {sample_slack} password=my-secret-password",
    )
    completed = ToolCallCompleted(
        trace_id=uuid4(),
        success=False,
        duration_ms=50,
        output_preview=f"stdout={sample_slack}",
        error=f"failed: {sample_slack}",
    )
    terminal = TerminalCommandExecuted(
        trace_id=uuid4(),
        terminal_id="term-1",
        shell_id="pwsh",
        command=f"SLACK_TOKEN={sample_slack} python scripts/check.py",
    )

    started_payload = event_to_ws_envelope(started)["payload"]
    completed_payload = event_to_ws_envelope(completed)["payload"]
    terminal_payload = event_to_ws_envelope(terminal)["payload"]

    assert sample_slack not in started_payload["args_preview"]
    assert "my-secret-password" not in started_payload["args_preview"]
    assert sample_slack not in completed_payload["error"]
    assert sample_slack not in completed_payload["output_preview"]
    assert sample_slack not in terminal_payload["command"]
    assert "python scripts/check.py" in terminal_payload["command"]
