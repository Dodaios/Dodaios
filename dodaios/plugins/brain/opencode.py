"""OpenCode Brain — answer through the user's own OpenCode install, no Dodaios key.

This provider drives the official ``opencode`` CLI in headless mode
(``opencode run --format json``). OpenCode brings its own model access: the
providers the person signed in to with ``opencode auth login``, the keys in its
own environment, and the free ``opencode/*`` models it ships with. Dodaios
stores no credential for it.

It is a sibling of :class:`dodaios.plugins.brain.claude_cli.ClaudeCliBrain` and
:class:`dodaios.plugins.brain.antigravity.AntigravityBrain`: a CLI turn is
seconds, not milliseconds, so it is not a voice brain. It serves callers that
already wait seconds for a result whose text IS the product (the Agentic IDE
prompt composer, background writers).

Safety: every turn runs an agent of its own in an empty temporary directory
with every tool denied (:func:`_no_tools_env`), so the model cannot edit files or
run commands even when a prompt asks it to.

Two shapes, chosen by the caller through ``structured_prompts``:

* **Conversational** (default) — a light "answer in one to three sentences"
  wrapper with the recent turns. The heavy router system prompt is dropped.
* **Structured** — the caller's contract and payload go to stdin verbatim.
  OpenCode has no system-prompt flag, so the contract is prepended
  (``native_system_prompt = False``) and the subscription resolver prefers a
  sibling with a real system channel when one is signed in.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator
from contextlib import closing, suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.protocols import BrainDelta, BrainRequest

from .cli_prompt_context import (
    render_cli_conversational_prompt,
    render_structured_prompt,
)

log = logging.getLogger(__name__)

# Hard cap for one turn. Callers with their own budget pass ``cli_timeout_s``.
_CLI_TIMEOUT_S: float = 120.0

# The caller's no-progress watchdog resets on any delta, so the wait loop yields
# an empty delta this often while the CLI works.
_TICK_S: float = 3.0

_CLI_SYSTEM = (
    "You are the user's concise and friendly voice assistant. Answer the user's "
    "message directly in one to three short sentences. Reply in plain text only "
    "— do not run any commands, do not read or edit files, do not use tools."
)

# Recent turns that ride along on the conversational path.
_CONVO_TURNS = 6

# Optional flags, each used only when this install's ``opencode run --help``
# lists it, so an older CLI still answers instead of exiting on an unknown flag.
# ``--pure`` skips external plugins: they are start-up cost on a text-only turn,
# and a user plugin must not hook a brain call.
_OPTIONAL_FLAGS: tuple[str, ...] = ("--pure",)

_supported_flags: frozenset[str] | None = None
_probe_lock = threading.Lock()
_HELP_PROBE_TIMEOUT_S = 20.0
_FLAG_RE = re.compile(r"--[a-z][a-z0-9-]*")


def _argv_prefix() -> list[str]:
    """The command that launches OpenCode, or raise ``RuntimeError``.

    Reuses the agent-chat resolver, which augments PATH for a GUI-launched
    process and looks behind the Windows npm shim.
    """
    from dodaios.agent_chat.runner_cli import CliUnavailable, opencode_argv_prefix

    try:
        return opencode_argv_prefix()
    except CliUnavailable as exc:
        raise RuntimeError(
            "OpenCode is not installed. Install it from https://opencode.ai "
            "(npm i -g opencode-ai), then pick a model with 'opencode auth login' "
            "or use one of its free models."
        ) from exc


def _no_tools_env() -> dict[str, str]:
    """The environment of a turn without tools: its text is the product."""
    from dodaios.agent_chat.dodaios_harness import apply_opencode_read_only_env

    return apply_opencode_read_only_env(dict(os.environ), ("*",))


def _probe_flags(prefix: list[str]) -> frozenset[str]:
    """Long options ``opencode run`` understands (probed once per process)."""
    global _supported_flags
    with _probe_lock:
        if _supported_flags is not None:
            return _supported_flags
        flags: frozenset[str] = frozenset()
        try:
            proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
                [*prefix, "run", "--help"],
                capture_output=True,
                timeout=_HELP_PROBE_TIMEOUT_S,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
            text = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
            flags = frozenset(_FLAG_RE.findall(text))
        except (OSError, subprocess.SubprocessError) as exc:
            log.info("OpenCodeBrain: help probe failed (%s); optional flags off", exc)
        _supported_flags = flags
        return flags


# Preferred free model when none is configured. Background work must never bill
# a key on its own, and OpenCode's own default may be a keyed provider it found
# in the environment, so an unset model resolves to a free ``opencode/*`` one.
_PREFERRED_FREE_MODEL = "opencode/big-pickle"


# OpenCode's ids for model servers on this computer: nothing is billed there.
_LOCAL_PROVIDERS = frozenset({"ollama", "lmstudio", "llama.cpp"})
# Its ids for plans with a flat fee, besides every "...-coding-plan". Their key
# opens the plan; no call is billed.
_FLAT_FEE_PROVIDERS = frozenset({"opencode-go", "kimi-for-coding"})


def _is_free(model: str) -> bool:
    return model.startswith("opencode/") and (
        model.endswith("-free") or model == _PREFERRED_FREE_MODEL
    )


def _read_jsonc(path: Path) -> Any:
    """A JSON file as OpenCode reads it: comments and a comma before a bracket are fine."""
    text = path.read_text(encoding="utf-8")
    for extra in (r"//[^\n]*|/\*.*?\*/", r",(?=\s*[}\]])"):
        text = re.sub(r'("(?:[^"\\]|\\.)*")|' + extra, lambda m: m[1] or "", text, flags=re.S)
    return json.loads(text)


def _runs_here(provider: str) -> bool:
    """Whether the person's OpenCode config puts ``provider`` on this computer."""
    home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    url = ""
    for name in ("opencode.json", "opencode.jsonc"):  # the second one wins, as in OpenCode
        with suppress(OSError, ValueError, KeyError, TypeError):  # not known to be local
            config = _read_jsonc(Path(home) / "opencode" / name)
            url = str(config["provider"][provider]["options"]["baseURL"])
    try:
        return urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}
    except ValueError:  # no address: not known to be local
        return False


def _billed_by_key(model: str) -> bool:
    """Whether a turn on ``model`` may cost money per token.

    Free models, local servers, plans with a flat fee and a provider the person
    signed in to with their account (OpenCode notes it as ``oauth``) do not.
    Anything else runs on a key, stored in OpenCode or found in the environment.
    """
    provider = model.partition("/")[0]
    if "-coding-plan" in provider or provider in _FLAT_FEE_PROVIDERS:
        return False
    if not model or _is_free(model) or provider in _LOCAL_PROVIDERS or _runs_here(provider):
        return False
    data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    try:
        logins = json.loads((Path(data) / "opencode" / "auth.json").read_text(encoding="utf-8"))
        return logins[provider]["type"] != "oauth"
    except (OSError, ValueError, KeyError, TypeError):  # no readable sign-in: no plan
        return True


def pick_free_model(model_ids: list[str]) -> str | None:
    """The free OpenCode model to use when none is configured, or None."""
    free = [mid for mid in model_ids if _is_free(mid)]
    if _PREFERRED_FREE_MODEL in free:
        return _PREFERRED_FREE_MODEL
    return free[0] if free else None


def _installed_free_model() -> str | None:
    """Blocking: ask the installed CLI for its models and pick a free one."""
    try:
        from dodaios.agent_chat.runner_cli import read_opencode_models

        ids = [str(row.get("id") or "") for row in read_opencode_models()]
    except Exception as exc:  # broad-except: no list means no free pick
        log.info("OpenCodeBrain: model list unavailable (%s)", type(exc).__name__)
        return None
    return pick_free_model(ids)


def _build_argv(prefix: list[str], model: str | None, supported: frozenset[str]) -> list[str]:
    """Headless, read-only, JSON-event run; the prompt travels on stdin."""
    from dodaios.agent_chat.dodaios_harness import OPENCODE_READ_ONLY_AGENT

    argv = [*prefix, "run", "--format", "json", "--agent", OPENCODE_READ_ONLY_AGENT]
    argv.extend(flag for flag in _OPTIONAL_FLAGS if flag in supported)
    if model:
        argv.extend(["--model", model])
    return argv


def _build_cli_prompt(req: BrainRequest) -> str:
    """Flatten the last few conversational turns into one prompt."""
    return render_cli_conversational_prompt(
        req, cli_system=_CLI_SYSTEM, max_turns=_CONVO_TURNS
    )


def parse_events(stdout: str) -> tuple[str, str | None]:
    """Answer text and error message from ``opencode run --format json`` output.

    The output is one JSON event per line. ``text`` events carry the answer in
    ``part.text``; an ``error`` event carries ``error.data.message`` or
    ``error.name``. Lines that are not JSON are ignored.
    """
    texts: list[str] = []
    error: str | None = None
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:  # a partial or non-JSON line carries no answer text
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "text":
            part = event.get("part")
            text = part.get("text") if isinstance(part, dict) else None
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())
        elif kind == "error":
            err = event.get("error")
            message = None
            if isinstance(err, dict):
                data = err.get("data")
                if isinstance(data, dict) and isinstance(data.get("message"), str):
                    message = data["message"]
                elif isinstance(err.get("name"), str):
                    message = err["name"]
            error = message or "OpenCode reported an error."
    return "\n\n".join(texts), error


def _in_database(query: str, *args: str) -> list[str]:
    """The first column of a read-only query on the CLI's own database."""
    share = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    path = Path(share).resolve() / "opencode" / (os.environ.get("OPENCODE_DB") or "opencode.db")
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1.0)) as db:
            return [str(row[0]) for row in db.execute(query, args)]
    except (sqlite3.Error, ValueError):  # no database yet, or one of an older version
        return []


async def _delete_sessions(workdir: str) -> None:
    """Take the session of a turn in ``workdir`` out of the person's database again."""
    query = "SELECT id FROM session WHERE directory LIKE ?"
    for session in await asyncio.to_thread(_in_database, query, f"%{Path(workdir).name}"):
        argv = [*_argv_prefix(), "session", "delete", session]
        try:
            await asyncio.to_thread(
                subprocess.run,
                argv,
                cwd=workdir,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=True,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("OpenCodeBrain: a session was not deleted (%s)", type(exc).__name__)


class OpenCodeBrain:
    name: str = "opencode"
    context_window: int = 200_000
    supports_tools: bool = True  # ignored on the CLI path (mirrors the siblings)
    supports_vision: bool = False
    # OpenCode has no system-prompt flag; a structured contract is prepended.
    native_system_prompt: bool = False
    # Without a picked model it answers on free hosted ones, for anybody.
    needs_no_login: bool = True

    def __init__(
        self,
        model: str | None = None,
        structured_prompts: bool = False,
        cli_timeout_s: float | None = None,
    ) -> None:
        # Empty means "a free OpenCode model" (see ``pick_free_model``).
        self._model = (model or "").strip() or None
        self._structured_prompts = bool(structured_prompts)
        try:
            budget = float(cli_timeout_s) if cli_timeout_s is not None else 0.0
        except (TypeError, ValueError):  # an unreadable budget falls back to the default cap
            budget = 0.0
        self._cli_timeout_s = budget if budget > 0 else _CLI_TIMEOUT_S

    @staticmethod
    def subscription_connected() -> bool:
        """Whether OpenCode can answer background work now without billing a key.

        OpenCode owns its model access (its own logins, its own keys, its free
        models), so an installed CLI is ready, unless the model picked for it
        runs on a key: that work never bills one. Never raises.
        """
        try:
            from dodaios.agent_chat.runner_cli import cli_installed
            from dodaios.core import config

            picked = (config.load_config().brain.providers or {}).get("opencode")
            return cli_installed("opencode-cli") and not _billed_by_key(
                str(getattr(picked, "model", "") or "").strip()
            )
        except Exception:  # broad-except: a probe degrades, never raises
            log.debug("subscription_connected: a probe degrades, never raises", exc_info=True)
            return False

    @staticmethod
    def signed_in() -> bool:
        """Whether the person can use OpenCode, also on a model billed by key."""
        from dodaios.agent_chat.runner_cli import cli_installed

        return cli_installed("opencode-cli")

    def can_call_tools(self) -> bool:
        """The CLI path takes a flattened prompt and drops Dodaios tools."""
        return False

    def _render_prompt(self, req: BrainRequest) -> str:
        if self._structured_prompts:
            return render_structured_prompt(req)
        return _build_cli_prompt(req)

    async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
        prefix = _argv_prefix()
        supported = await asyncio.to_thread(_probe_flags, prefix)
        model = self._model or await asyncio.to_thread(_installed_free_model)
        if not model:
            raise RuntimeError(
                "OpenCode has no model set and no free model available. Pick a "
                "model for OpenCode in Settings."
            )
        if model.startswith("-"):  # it would be read as another option
            raise RuntimeError("The model set for OpenCode is not a model id.")
        argv = _build_argv(prefix, model, supported)
        prompt = self._render_prompt(req)
        limit = getattr(req, "timeout_s", None) or self._cli_timeout_s
        async for delta in self._run(argv, prompt, limit):
            yield delta

    async def _run(
        self, argv: list[str], prompt: str, limit: float
    ) -> AsyncIterator[BrainDelta]:
        workdir = tempfile.mkdtemp(prefix="dodaios-opencode-brain-")
        creationflags = NO_WINDOW_CREATIONFLAGS if sys.platform == "win32" else 0
        log.info("OpenCodeBrain: spawning (prompt=%d chars)", len(prompt))
        t0 = time.monotonic()
        # A session holds the whole prompt, and this one is not the person's to keep. The login
        # to an OpenCode organisation is in the same database: there it is deleted afterwards.
        login = await asyncio.to_thread(_in_database, "SELECT id FROM account LIMIT 1")
        env = _no_tools_env() | {"PWD": workdir}  # the CLI reads its folder from there
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=workdir,
                env=env if login else {**env, "OPENCODE_DB": ":memory:"},
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
            )
        except OSError as exc:
            with suppress(OSError):
                shutil.rmtree(workdir, ignore_errors=True)
            log.warning("OpenCodeBrain: spawn failed: %s", exc)
            raise RuntimeError(f"OpenCode could not be launched: {exc}") from exc

        comm_task = asyncio.create_task(proc.communicate(input=prompt.encode("utf-8")))
        deadline = t0 + limit
        stdout_bytes = b""
        stderr_bytes = b""

        async def _kill() -> None:
            if not comm_task.done():
                comm_task.cancel()
            pid = getattr(proc, "pid", None)
            if sys.platform == "win32" and isinstance(pid, int) and pid > 0:
                # The Windows launcher may sit in front of node; kill the tree.
                with suppress(Exception):
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill",
                        "/PID",
                        str(pid),
                        "/T",
                        "/F",
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                        creationflags=creationflags,
                    )
                    await asyncio.wait_for(killer.wait(), timeout=3.0)
            with suppress(Exception):
                proc.kill()
            with suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            with suppress(asyncio.CancelledError, Exception):
                await comm_task

        try:
            while True:
                slice_timeout = min(_TICK_S, deadline - time.monotonic())
                if slice_timeout <= 0:
                    raise TimeoutError
                done, _ = await asyncio.wait({comm_task}, timeout=slice_timeout)
                if done:
                    stdout_bytes, stderr_bytes = comm_task.result()
                    break
                yield BrainDelta(content="")
        except asyncio.CancelledError:
            await _kill()
            log.info("OpenCodeBrain: cancelled (killed)")
            raise
        except TimeoutError as exc:
            await _kill()
            log.warning("OpenCodeBrain: no answer within %.0fs (killed)", limit)
            raise RuntimeError(
                f"OpenCode did not answer within {limit:.0f}s."
            ) from exc
        finally:
            if login:
                await _delete_sessions(workdir)
            with suppress(OSError):
                shutil.rmtree(workdir, ignore_errors=True)

        answer, error = parse_events(stdout_bytes.decode("utf-8", errors="replace"))
        elapsed = time.monotonic() - t0
        if error:
            # Its text can quote the prompt; it travels in the exception only.
            log.warning(
                "OpenCodeBrain: CLI reported an error after %.1fs (%d chars)", elapsed, len(error)
            )
            raise RuntimeError(f"OpenCode failed: {error}")
        if not answer:
            detail = stderr_bytes.decode("utf-8", errors="replace").strip()[:300]
            log.warning(
                "OpenCodeBrain: empty answer after %.1fs rc=%s (%d chars of detail)",
                elapsed,
                proc.returncode,
                len(detail),
            )
            raise RuntimeError("OpenCode returned no answer" + (f": {detail}" if detail else "."))

        log.info("OpenCodeBrain turn ok: %d chars in %.1fs", len(answer), elapsed)
        yield BrainDelta(content=answer)
        yield BrainDelta(finish_reason="stop")

    def estimate_cost(self, req: BrainRequest) -> float:
        # OpenCode bills through its own logins and keys, not through Dodaios.
        return 0.0


def _reset_for_tests() -> None:
    global _supported_flags
    _supported_flags = None
