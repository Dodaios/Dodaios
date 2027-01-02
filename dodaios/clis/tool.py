"""``CliTool`` — one instance per connected CLI, implements the Tool protocol.

- **One tool per CLI**, not per subcommand.
- **Binary guard** — the first word the program gets MUST be ``spec.binary_name``.
- **ENV injection via ``CliAuthManager.env_for()``**.
- **Usage logging** — every call is recorded in the SQLite database.
- **Output truncation** — stdout 4000 chars, stderr 2000 chars.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import sys
import time
from typing import Any

from dodaios.cli_ctl.client import as_assistant
from dodaios.clis.auth import CliAuthManager
from dodaios.clis.spec import CliSpec
from dodaios.clis.usage_log import UsageLog
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS, resolve_executable
from dodaios.core.protocols import ExecutionContext, ToolResult

log = logging.getLogger(__name__)

TOOL_NAME_PREFIX = "cli_"
DEFAULT_TIMEOUT_S = 60.0
MAX_STDOUT_CHARS = 4000
MAX_STDERR_CHARS = 2000
# A `<cli> --help` invocation is the model's self-discovery channel (CLI-first
# design). Help output is large (gcloud --help is ~18k chars) and the normal
# 4000-char cap truncates BEFORE the command-group list, so the model can't
# discover commands. Help calls get a larger cap.
MAX_HELP_STDOUT_CHARS = 16000

# Per-CLI environment that forces non-interactive execution. A prompting CLI
# (live repro 2026-06-17: ``gcloud billing budgets list`` emitted
# "Would you like to enable and retry (y/N)?") would otherwise block on stdin
# until the timeout under ``pythonw.exe`` (no console). Keyed by ``binary_name``;
# combined with ``stdin=DEVNULL`` so a prompt fails fast with a real stderr.
_NONINTERACTIVE_ENV: dict[str, dict[str, str]] = {
    "gcloud": {"CLOUDSDK_CORE_DISABLE_PROMPTS": "1"},
}


def _noninteractive_env_for(binary_name: str) -> dict[str, str]:
    """Return the non-interactive env additions for a CLI, or ``{}`` if none."""
    return dict(_NONINTERACTIVE_ENV.get(binary_name, {}))


def _is_help_command(parts: list[str]) -> bool:
    """True if the invocation is a help/discovery call (``--help``/``-h``/``help``).

    Help output is allowed a larger stdout cap so the model can self-discover
    commands. ``help`` is only treated as help as a SUBCOMMAND (parts[1:]), never
    as the binary itself.
    """
    if "--help" in parts or "-h" in parts:
        return True
    return len(parts) > 1 and "help" in parts[1:]


def _split_command(command: str) -> list[str]:
    if sys.platform != "win32":
        return shlex.split(command)
    # posix=False keeps the backslashes of a path, and the quotes around a word
    # or an option's value.
    parts = shlex.split(command, posix=False)
    quotes = re.compile(r"^(--?[\w-]+=)?([\"'])(.*)\2$", re.S)
    return [quotes.sub(lambda m: (m[1] or "") + m[3], part) for part in parts]


def _unsafe_in_a_batch_file(arg: str) -> bool:
    if set("&|<>^%\r\n!") & set(arg) or arg.count('"') % 2:
        return True
    if re.search(r"\s", arg) and '"' not in arg:
        return False  # it arrives in quotes, where parentheses are only text
    # Elsewhere they have to belong to a word: ``value(name)``, not ``(a)``.
    text, inner = arg, re.compile(r"(?<=\w)\([^()\"]*\)")
    while inner.search(text):
        text = inner.sub("", text)
    return "(" in text or ")" in text


def _windows_batch_arg_error(binary_name: str, parts: list[str]) -> str | None:
    """Reject cmd.exe metacharacters when invoking Windows ``.cmd``/``.bat`` shims."""
    if sys.platform != "win32" or not parts[0].lower().endswith((".cmd", ".bat")):
        return None
    # In a block of the shim a parenthesis can end it, and only ``else`` starts a
    # command behind that: ``--format=value(name)`` may pass, ``) else calc`` not.
    if any(map(_unsafe_in_a_batch_file, parts[1:])) or re.search(
        r"\)[\s,;=]*else\b", " ".join(parts[1:]), re.I
    ):
        return (
            "Refused: unsafe cmd.exe metacharacter in argument to "
            f"Windows batch shim '{binary_name}'."
        )
    return None


def _told_who_calls(env: dict[str, str], ctx: ExecutionContext) -> dict[str, str]:
    """``env`` with whom the app's own CLI works for. It then refuses what the app keeps from the
    assistant (the control key it holds would let such a call through), and outside Bypass also
    what asks. Harmless for others."""
    from dodaios.safety.bypass import started_outside
    from dodaios.safety.tool_executor import runs_in_bypass

    in_bypass = runs_in_bypass(getattr(ctx, "config", None))
    return as_assistant(env, asks=not in_bypass, outside=started_outside())


class CliTool:
    def __init__(
        self,
        spec: CliSpec,
        *,
        auth: CliAuthManager,
        usage_log: UsageLog,
    ) -> None:
        self._spec = spec
        self._auth = auth
        self._usage = usage_log
        self.name: str = f"{TOOL_NAME_PREFIX}{spec.name}"
        self.display_name: str = spec.display_name
        self.description: str = self._build_description(spec)
        self.risk_tier: str = spec.risk.default_tier
        #: Catalog patterns ("gcloud * list *") match the command argument only.
        self.whitelist_command_arg: str = "command"
        self.schema: dict[str, Any] = {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": (
                        f"Full {spec.binary_name} command including arguments. "
                        f"Must start with '{spec.binary_name}'."
                    ),
                },
                "timeout_s": {
                    "type": "number",
                    "description": "Maximale Laufzeit in Sekunden (default 60).",
                    "default": DEFAULT_TIMEOUT_S,
                },
                "cwd": {
                    "type": "string",
                    "description": "Arbeitsverzeichnis (optional).",
                    "default": "",
                },
            },
            "required": ["command"],
        }

    @staticmethod
    def _build_description(spec: CliSpec) -> str:
        lines = [f"{spec.display_name} — {spec.description}"]
        if spec.tool_schema_examples:
            lines.append("Examples:")
            for ex in spec.tool_schema_examples:
                lines.append(f"  - {ex}")
        # Jarvis's own CLI ships its whole command tree in the description, so
        # the model calls `jarvisctl skills enable X` directly instead of
        # discovering it through `--help` rounds (2026-08-18: three such rounds
        # ate a 45 s tool budget). Static data, parity-tested against the live
        # Typer app — never an import of the CLI on the brain build path.
        if spec.name == "jarvisctl":
            try:
                from dodaios.cli_ctl.command_index import render_command_index

                lines.append(render_command_index())
            except Exception:  # noqa: BLE001 — a missing index costs help rounds, not the tool
                log.debug("jarvisctl command index unavailable", exc_info=True)
        return "\n".join(lines)

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        command = (args.get("command") or "").strip()
        timeout_s = float(args.get("timeout_s") or DEFAULT_TIMEOUT_S)
        cwd = args.get("cwd") or None

        if not command:
            return ToolResult(success=False, output=None, error="command fehlt")
        try:
            parts = _split_command(command)
        except ValueError as exc:
            return ToolResult(success=False, output=None, error=f"parse error: {exc}")
        # Judged on the word that is started, not on the text: ``str.split`` cuts at
        # white space that shlex keeps, and ``gws<no-break space>/x`` is another file.
        if not parts or parts[0] != self._spec.binary_name:
            return ToolResult(
                success=False,
                output=None,
                error=(
                    f"command must start with '{self._spec.binary_name}' — "
                    f"got '{command[:40]}...'"
                ),
            )
        # Resolve argv[0] to the full on-disk path so .cmd/.bat/.ps1 shims
        # (gcloud, npm, vercel, ...) are exec'able under shell=False on Windows.
        # The binary guard above already pinned parts[0] to spec.binary_name.
        parts[0] = resolve_executable(parts[0])
        batch_error = _windows_batch_arg_error(self._spec.binary_name, parts)
        if batch_error is not None:
            return ToolResult(success=False, output=None, error=batch_error)
        stdout_cap = (
            MAX_HELP_STDOUT_CHARS if _is_help_command(parts) else MAX_STDOUT_CHARS
        )

        env = os.environ.copy()
        env.update(self._auth.env_for(self._spec))
        # Force non-interactive execution so a prompt (e.g. gcloud's
        # "Would you like to enable and retry (y/N)?") fails fast with a real
        # stderr instead of hanging on stdin (live repro 2026-06-17).
        env.update(_noninteractive_env_for(self._spec.binary_name))
        env = _told_who_calls(env, ctx)

        started_ms = int(time.time() * 1000)
        row_id = self._usage.record_start(
            cli_name=self._spec.name,
            full_command=command,
            caller="brain",
            trace_id=str(ctx.trace_id) if ctx and ctx.trace_id else None,
            cwd=str(cwd) if cwd else None,
            started_at_ms=started_ms,
        )

        try:
            proc = await asyncio.create_subprocess_exec(
                *parts,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                env=env,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
            except TimeoutError:
                proc.kill()
                await proc.wait()
                self._usage.record_failure(
                    row_id,
                    error=f"Timeout nach {timeout_s}s",
                    finished_at_ms=int(time.time() * 1000),
                )
                return ToolResult(
                    success=False,
                    output=None,
                    error=f"Timeout nach {timeout_s}s",
                )
        except FileNotFoundError as exc:
            self._usage.record_failure(
                row_id,
                error=str(exc),
                finished_at_ms=int(time.time() * 1000),
            )
            return ToolResult(success=False, output=None, error=f"binary not found: {exc}")
        except Exception as exc:  # noqa: BLE001
            self._usage.record_failure(
                row_id,
                error=str(exc),
                finished_at_ms=int(time.time() * 1000),
            )
            return ToolResult(success=False, output=None, error=str(exc))

        stdout = (out_b or b"").decode("utf-8", errors="replace")
        stderr = (err_b or b"").decode("utf-8", errors="replace")
        finished_ms = int(time.time() * 1000)
        exit_code = proc.returncode if proc.returncode is not None else -1
        self._usage.record_finish(
            row_id,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            finished_at_ms=finished_ms,
        )

        success = exit_code == 0
        return ToolResult(
            success=success,
            output={
                "exit_code": exit_code,
                "stdout": stdout[:stdout_cap],
                "stderr": stderr[:MAX_STDERR_CHARS],
                "duration_ms": finished_ms - started_ms,
            },
            error=None if success else f"exit {exit_code}",
        )


__all__ = ["CliTool", "TOOL_NAME_PREFIX", "DEFAULT_TIMEOUT_S"]
