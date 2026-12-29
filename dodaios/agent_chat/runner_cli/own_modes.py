"""Where each coding CLI keeps the access mode a person starts it in (``dodaios.agent_own_mode``).

The names of the files and the words in them are the vendors'. A word whose mode a chat thread
cannot keep, because the CLI has no way to ask there, has no thread mode (``Own("")``). One the
runner cannot pass on as it is stands for the next lower rung, never for a higher one.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from dodaios.agent_own_mode import OWN_SETTINGS, Own, OwnMode, SettingsFile, known, setting

# --------------------------------------------------- Claude Code, and GLM on its binary

_CLAUDE_WORDS: Final[dict[str, Own | str]] = {
    "manual": "default",
    **{
        mode: mode
        for mode in ("default", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions")
    },
}

#: What switches a mode off: the person's own settings, or an organisation's.
_CLAUDE_OFF: Final[dict[str, tuple[tuple[str, ...], ...]]] = {
    "bypassPermissions": (("permissions", "disableBypassPermissionsMode"),),
    "auto": (("disableAutoMode",), ("permissions", "disableAutoMode")),
}


def _claude_policy_folder() -> Path:
    if sys.platform == "win32":
        return Path(r"C:\Program Files\ClaudeCode")
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    return Path("/etc/claude-code")


def _claude_policies() -> list[Mapping[str, Any]]:
    """What an organisation set for this computer. As root outside a sandbox Claude Code does
    not start in Bypass either."""
    from dodaios.agent_chat import runner_cli

    folder = _claude_policy_folder()
    parts = sorted(folder.glob("managed-settings.d/[!.]*.json"))  # merged in this order
    paths = (folder / "managed-settings.json", *parts)
    found = [json.loads(p.read_text(encoding="utf-8-sig")) for p in paths if p.is_file()]
    if runner_cli._claude_refuses_bypass_here():  # noqa: SLF001
        found.append({"permissions": {"disableBypassPermissionsMode": "disable"}})
    return found


def _claude_refuses(mode: str, layers: Sequence[Mapping[str, Any]]) -> bool:
    return any(
        setting(data, *key) == "disable" for data in layers for key in _CLAUDE_OFF.get(mode, ())
    )


CLAUDE: Final[OwnMode] = OwnMode(
    files=(SettingsFile("settings.json", login="claude"),),
    read=lambda data: known(setting(data, "permissions", "defaultMode"), _CLAUDE_WORDS),
    asks=Own("default"),
    fresh="auto",
    policies=_claude_policies,
    policy_folder=lambda: _claude_policy_folder(),  # noqa: PLW0108 - a test names another one
    refuses=_claude_refuses,
    lower={"bypassPermissions": "auto", "auto": "default"},
)

#: Z.ai's endpoint has not Anthropic's own classifier, so the CLI starts in Ask there instead of
#: Auto. No added login: it always runs on the usual folder.
GLM: Final[OwnMode] = replace(
    CLAUDE,
    files=(SettingsFile("settings.json", folder="~/.claude", moved_by="CLAUDE_CONFIG_DIR"),),
    fresh="",
    refuses=lambda mode, layers: mode == "auto" or _claude_refuses(mode, layers),
    lower={"bypassPermissions": "acceptEdits", "auto": "default"},
)

# ------------------------------------------------------------------------------- Codex

#: ``default_permissions`` stands in for ``sandbox_mode`` where both are set. What a profile of
#: the person's own making allows, nobody here knows.
_CODEX_PROFILES: Final[dict[str, str]] = {
    ":read-only": "read-only",
    ":workspace": "workspace-write",
    ":danger-full-access": "danger-full-access",
}


def _codex_mode(data: Mapping[str, Any]) -> Own | None:
    """The sandbox and the approval policy are one choice, and Codex' own default stands in for
    the one that is missing. ``exec`` declines what would ask a person, so a thread that asks one
    stays in its sandbox; a terminal asks."""
    approval, reviewer = data.get("approval_policy"), data.get("approvals_reviewer")
    sandbox, profile = data.get("sandbox_mode"), data.get("default_permissions")
    if profile is not None:
        sandbox = _CODEX_PROFILES.get(str(profile), profile)
    if approval is None and sandbox is None:
        return None
    if sandbox not in (None, "read-only", "workspace-write", "danger-full-access"):
        raise ValueError(f"the sandbox {sandbox!r} is not known here")
    by_kind = isinstance(approval, Mapping)  # what asks is set for each kind of request
    if not by_kind and approval not in (None, "untrusted", "on-request", "on-failure", "never"):
        raise ValueError(f"the approval policy {approval!r} is not known here")
    if approval == "untrusted" or sandbox == "read-only":
        return Own("sandbox-read-only", pane="read-only")
    if sandbox == "danger-full-access":
        return Own("full-access" if approval == "never" else "auto")
    if approval == "never":
        return Own("sandbox-only")
    if approval is None or (reviewer is None and not by_kind):
        return Own("auto")
    if reviewer in ("auto_review", "guardian_subagent") and not by_kind:
        return Own("approve-for-me")
    return Own("sandbox-only", pane="auto")


def _codex(data: Mapping[str, Any]) -> Own | None:
    """An older Codex takes a named profile over the top of the file: the lower of both."""
    from dodaios.agent_chat.permissions import allows_more

    own = _codex_mode(data)
    profile = setting(data, "profiles", str(data.get("profile") or ""))
    named = _codex_mode({**data, **profile}) if isinstance(profile, Mapping) else None
    if own is None or named is None:
        return own or named
    return named if allows_more("codex-cli", own.thread, "codex-cli", named.thread) else own


#: What the person set and nobody here understands may allow less than any mode that writes.
CODEX: Final[OwnMode] = OwnMode(
    files=(SettingsFile("config.toml", login="codex"),), read=_codex,
    asks=Own("sandbox-read-only", pane="read-only"), unread=Own("approve-for-me"),
)

# ------------------------------------------------------------------------- Antigravity

_AGY_TOOLS: Final[tuple[str | None, ...]] = (
    None, "request-review", "proceed-in-sandbox", "always-proceed", "strict",
)
#: An empty word is its "Request review". Not every login has its Auto: the rung below it.
_AGY_WORDS: Final[dict[str, Own | str]] = {
    "": "default", "auto": "accept-edits", "accept-edits": "accept-edits", "plan": "plan",
}


def _agy(data: Mapping[str, Any]) -> Own | None:
    tools, mode = data.get("toolPermission"), known(data.get("agentMode"), _AGY_WORDS)
    if tools not in _AGY_TOOLS:
        raise ValueError(f"the tool permission {tools!r} is not known here")
    if mode == Own("plan"):
        return mode
    if tools == "always-proceed":
        return Own("skip-permissions")
    if tools == "strict" or (tools and mode is None):
        return Own("default")
    return mode


AGY: Final[OwnMode] = OwnMode(
    files=(SettingsFile("settings.json", folder="~/.gemini/antigravity-cli"),),
    read=_agy,
    asks=Own("default"),
)

# -------------------------------------------------------------------------------- Grok

#: Print mode declines what would ask, and a declined command ends the turn.
_GROK_ASKS: Final[Own] = Own("", pane="default")
_GROK_WORDS: Final[dict[str, Own]] = {
    "always-approve": Own("bypassPermissions"),
    "bypassPermissions": Own("bypassPermissions"),
    "auto": Own("auto"),
    "dontAsk": Own("dontAsk"),
    "plan": Own("plan"),
    "acceptEdits": Own("", pane="acceptEdits"),
}


def _grok(data: Mapping[str, Any]) -> Own | None:
    if setting(data, "ui", "yolo") is True:
        return Own("bypassPermissions")
    word = setting(data, "ui", "permission_mode") or setting(data, "ui", "approval_mode")
    # Grok reads a word it does not know as "ask".
    return None if word is None else _GROK_WORDS.get(str(word), _GROK_ASKS)


GROK: Final[OwnMode] = OwnMode(
    files=(SettingsFile("config.toml", login="grok-build"),), read=_grok, asks=_GROK_ASKS
)

# -------------------------------------------------------------------------------- Kimi

#: Kimi's print mode never asks, whatever its settings say. In a terminal it reads them itself.
_KIMI_ASKS: Final[Own] = Own("", pane=OWN_SETTINGS)


def _kimi(data: Mapping[str, Any]) -> Own | None:
    if "default_yolo" in data:  # the older CLI
        return Own("auto") if data["default_yolo"] is True else _KIMI_ASKS
    return known(
        data.get("default_permission_mode"),
        {"auto": "auto", "manual": _KIMI_ASKS, "yolo": _KIMI_ASKS},
    )


KIMI: Final[OwnMode] = OwnMode(
    files=(
        SettingsFile("config.toml", folder="~/.kimi-code", moved_by="KIMI_CODE_HOME"),
        SettingsFile("config.toml", folder="~/.kimi", moved_by="KIMI_SHARE_DIR"),
    ),
    read=_kimi,
    asks=_KIMI_ASKS,
)

# --------------------------------------------------------------------- Cursor and Devin

#: Both let it edit and ask about what is not allowed yet. A thread cannot be asked, and
#: Cursor's own Ask mode only reads.
_CURSOR_ASKS: Final[Own] = Own("", pane=OWN_SETTINGS)

CURSOR: Final[OwnMode] = OwnMode(
    files=(SettingsFile("cli-config.json", folder="~/.cursor", moved_by="CURSOR_CONFIG_DIR"),),
    read=lambda data: known(
        data.get("approvalMode"),
        {"unrestricted": "auto", "allowlist": _CURSOR_ASKS, "auto-review": _CURSOR_ASKS},
    ),
    asks=Own("ask"),
)

#: Devin's own "auto" is another name for "normal", the mode that asks before edits; none of
#: its chat modes does.
_DEVIN_ASKS: Final[Own] = Own("", pane=OWN_SETTINGS)
_DEVIN_WORDS: Final[dict[str, Own | str]] = {
    "normal": _DEVIN_ASKS,
    "auto": _DEVIN_ASKS,
    "accept-edits": "accept-edits",
    "smart": "accept-edits",
    "dangerous": "bypass",
    "bypass": "bypass",
    "yolo": "bypass",
}

DEVIN: Final[OwnMode] = OwnMode(
    files=(
        SettingsFile("config.json", folder="~/.config/devin", windows=r"%APPDATA%\devin"),
    ),
    read=lambda data: known(data.get("permission_mode"), _DEVIN_WORDS),
    asks=_DEVIN_ASKS,
)

# -------------------------------------------------------------- CLIs without such a mode

OPENCODE: Final[OwnMode] = OwnMode(instead="It has rules, no mode; the CLI reads them itself.")
DSH: Final[OwnMode] = OwnMode(instead="The harness applies its own saved preset to every run.")
CUSTOM: Final[OwnMode] = OwnMode(instead="The command the person saved runs as written.")
