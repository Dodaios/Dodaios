"""Permission modes per agent-chat runner.

Every runner has its own idea of "how much may the agent do without asking":
Claude Code has ``--permission-mode`` (default / acceptEdits / plan /
bypassPermissions / dontAsk), the Codex CLI pairs a sandbox with an approval
policy (the TUI's Read-only / Auto / Full-access presets, plus headless
``--approve-for-me`` where its own reviewer model answers the prompts),
Antigravity's ``agy`` knows accept-edits, plan and a skip-permissions
switch, OpenCode's ``run`` has its own rules plus ``--auto`` and a read-only
plan agent, Kimi's print mode is autonomous by design, the DeepSeek harness
keeps its policy in its own settings, and the in-process API runner gates
its own tools. The composer
shows the ladder of the runner in use in the vendor's own words, and
:func:`normalize_permission` folds a mode onto the nearest one another runner
offers when a session moves between providers.

The top rung of every ladder is Bypass, whatever its vendor calls it: nothing
asks there (``dodaios.safety.bypass``), and its text says what that includes.

A coding agent's menu holds at most three stances: ask, the vendor's own
middle step, and everything (maintainer, 2026-11-14). For Claude Code that
is "Ask before edits", "Auto" and "Bypass permissions" (GLM, on the same
binary, keeps acceptEdits instead of Auto); dontAsk is no longer offered,
nor acceptEdits for Claude Code itself, and a stored session in one of them folds onto
the same stance (acceptEdits → auto, dontAsk → default). Codex's read-only
sandbox is what its Plan already is, so it is not offered twice.

``plan`` is special: every ladder that has it maps it onto "read and plan,
change nothing" (Claude Code's plan mode; a read-only sandbox on Codex; the
read-only tool set on the API runner). It is never a row of the permission
menu: the composer draws it as a Plan switch beside the permission pill.
While Plan is on, the pill names the mode the session goes back to when its
plan is approved; the session keeps that mode as ``build_mode``
(:func:`mode_after_plan`).

The **Jarvis surface** (the front page's chat — Jarvis with a keyboard, see
``dodaios.agent_chat.store.SURFACES``) shows ONE ladder whatever answers:
``ask`` / ``accept-edits`` / ``bypass`` plus ``plan``, the three stances
Claude Code's own modes express, in Claude Code's words (maintainer,
2026-08-25). A CLI seat folds them onto its vendor spelling through
:func:`normalize_permission`; the brain runner reads them as stances (see
``dodaios.agent_chat.approval_bridge``). ``bypass`` never overrides the
blacklist — ``RiskTierEvaluator.evaluate`` raises for a blacklisted call
before any approval logic runs, in every stance.

Single source of truth: the frontend receives the ladders through
``GET /api/agent-chat/catalog`` and never mirrors them (AP-4).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final


@dataclass(frozen=True, slots=True)
class PermissionMode:
    id: str
    label: str
    description: str
    #: The description under this name in the interface's own languages
    #: (``locales/access_modes``). Set where nothing asks: everybody has to be able to read that.
    text_key: str = ""

    def to_dict(self) -> dict[str, str]:
        mode = {"id": self.id, "label": self.label, "description": self.description}
        return {**mode, "text_key": self.text_key} if self.text_key else mode


# ----------------------------------------------------------------- ladders

#: What the person reads in the menu before they pick a mode where nothing asks.
_NOTHING_ASKS: Final[str] = (
    "It also pays, deletes for good and writes to new people without asking."
)

_CLAUDE: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "default",
        "Ask before edits",
        "Edits and commands wait for an approval card here in the chat.",
    ),
    PermissionMode(
        "auto",
        "Auto",
        "Approves routine actions itself, asks only for risky ones.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Reads and plans, changes nothing. Asks before building.",
    ),
    PermissionMode(
        "bypassPermissions",
        "Bypass permissions",
        f"Nothing asks. {_NOTHING_ASKS} Use it on a folder you can afford to lose.",
        "claude",
    ),
)

#: GLM Coding Plan drives the Claude Code binary, so it takes Claude Code's
#: words, but on Z.ai's endpoint. Claude Code's Auto needs Anthropic's own
#: classifier, so GLM's middle step stays Claude Code's acceptEdits.
_GLM: Final[tuple[PermissionMode, ...]] = (
    _CLAUDE[0],
    PermissionMode(
        "acceptEdits",
        "Auto-accept edits",
        "File edits in the working folder run. Shell commands still ask.",
    ),
    _CLAUDE[2],
    _CLAUDE[3],
)

_CODEX: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "approve-for-me",
        "Ask (auto-review)",
        "Codex's own reviewer approves or declines what would have asked you.",
    ),
    PermissionMode(
        "auto",
        "Auto",
        "Edits and commands run inside the working folder. Other folders and the "
        "network are blocked, unless Codex's own reviewer lets a command through.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Reads and plans in a read-only sandbox. Nothing is changed.",
    ),
    PermissionMode(
        "full-access",
        "Full access",
        f"No sandbox and no approvals. {_NOTHING_ASKS} The agent may touch anything on this "
        "machine.",
        "codex",
    ),
)

_AGY: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "accept-edits",
        "Auto-accept edits",
        "Edits in the working folder run. Commands wait for an approval card here in the chat. "
        "A thread on another computer runs them, because this CLI cannot ask there.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Reads and plans, changes nothing.",
    ),
    PermissionMode(
        "skip-permissions",
        "Skip permissions",
        f"Everything runs without asking. {_NOTHING_ASKS}",
        "everything",
    ),
)

_GROK: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "default",
        "Runs without asking",
        "Grok cannot ask back in a chat, so tools run. Plan is the read-only stance.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Reads and plans, changes nothing.",
    ),
    PermissionMode(
        "bypassPermissions",
        "Bypass permissions",
        f"Everything runs without asking. {_NOTHING_ASKS}",
        "everything",
    ),
)

_OPENCODE: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "default",
        "Ask before acting",
        "OpenCode's own rules decide. Anything they would ask about is declined.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "OpenCode's plan agent. Reads and plans, changes nothing.",
    ),
    PermissionMode(
        "auto",
        "Full access",
        f"Grants every permission that OpenCode's rules do not deny outright. {_NOTHING_ASKS}",
        "opencode",
    ),
)

_KIMI: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "auto",
        "Full access",
        f"Kimi runs on its own. Tools run without asking. {_NOTHING_ASKS}",
        "kimi",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Asks for a plan instead of action. Kimi does not enforce it, so read the plan first.",
    ),
)

_CUSTOM: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "auto",
        "CLI's own policy",
        f"Runs your CLI's command as written. That CLI decides what it may do. {_NOTHING_ASKS}",
        "custom",
    ),
)

_DSH: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "auto",
        "Harness policy",
        f"DeepSeek Harness's own settings decide what runs. Nothing asks. {_NOTHING_ASKS}",
        "dsh",
    ),
)

_CURSOR: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "ask",
        "Ask",
        "Read-only exploration. Nothing is changed.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Designs the approach before coding.",
    ),
    PermissionMode(
        "auto",
        "Agent",
        f"Full tool access. In the chat, edits apply without asking. {_NOTHING_ASKS}",
        "cursor",
    ),
)

#: Devin's own session modes, in its ids; one thread mode serves both entries.
_DEVIN: Final[tuple[PermissionMode, ...]] = (
    PermissionMode("ask", "Ask", "Answers questions. Nothing is changed."),
    PermissionMode("plan", "Plan", "Reads and plans, changes nothing."),
    PermissionMode(
        "accept-edits",
        "Code",
        "Writes and edits files. Devin asks here before what it will not do on its own.",
    ),
    PermissionMode(
        "smart",
        "Smart",
        "Also runs what Devin's own safety check judges safe, without asking you.",
    ),
    PermissionMode(
        "bypass",
        "Bypass permissions",
        f"Nothing asks. {_NOTHING_ASKS} What your organization's Devin rules would ask about "
        "is answered with yes.",
        "devin",
    ),
)

_API: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "ask",
        "Ask before acting",
        "Reads run freely. Edits, writes and shell commands wait for an approval "
        "card here in the chat.",
    ),
    PermissionMode(
        "accept-edits",
        "Auto-accept edits",
        "Edits and writes in the working folder run. Shell commands still ask.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Reads and plans. The agent gets no editing or shell tools.",
    ),
    PermissionMode(
        "auto",
        "Full access",
        f"Everything runs without asking. {_NOTHING_ASKS}",
        "everything",
    ),
)

_JARVIS: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "ask",
        "Ask before acting",
        "Reads run freely. Edits, commands and consequential actions wait for an approval card.",
    ),
    PermissionMode(
        "accept-edits",
        "Auto-accept edits",
        "File edits in the working folder run. Commands and consequential actions still ask.",
    ),
    PermissionMode(
        "plan",
        "Plan",
        "Reads and plans, changes nothing.",
    ),
    PermissionMode(
        "bypass",
        "Bypass permissions",
        f"Nothing asks. {_NOTHING_ASKS} Blacklisted actions stay blocked.",
        "assistant",
    ),
)

_SOCIETY: Final[tuple[PermissionMode, ...]] = (
    PermissionMode(
        "bypass",
        "Bypass permissions",
        f"Nothing asks. {_NOTHING_ASKS} Dodaios blocks, denied capabilities and credential "
        "boundaries still apply; vendor-native CLI tools use that runner's controls.",
        "team",
    ),
    PermissionMode(
        "ask",
        "Ask",
        "Read freely; show a decision in this chat before an action or write.",
    ),
    PermissionMode(
        "always_ask",
        "Always ask",
        "Show a decision in this chat before every Dodaios tool call, including reads.",
    ),
)

#: The ladder key of the Jarvis surface — not a runner, but the one word the
#: front page's composer shows whichever runner answers.
JARVIS_LADDER: Final[str] = "jarvis"

# runner (or JARVIS_LADDER) -> (ladder, default)
_LADDERS: Final[dict[str, tuple[tuple[PermissionMode, ...], str]]] = {
    "claude-cli": (_CLAUDE, "default"),
    "codex-cli": (_CODEX, "auto"),
    "agy-cli": (_AGY, "accept-edits"),
    "grok-cli": (_GROK, "default"),
    "opencode-cli": (_OPENCODE, "default"),
    "kimi-cli": (_KIMI, "auto"),
    "glm-cli": (_GLM, "default"),
    "dsh-cli": (_DSH, "auto"),
    "custom-cli": (_CUSTOM, "auto"),
    "cursor-cli": (_CURSOR, "ask"),
    "devin-cli": (_DEVIN, "accept-edits"),
    "devin-cloud-cli": (_DEVIN, "accept-edits"),
    "api": (_API, "ask"),
    JARVIS_LADDER: (_JARVIS, "ask"),
    "society": (_SOCIETY, "bypass"),
}

_DONT_ASK: Final[PermissionMode] = PermissionMode(
    "dontAsk",
    "Don't ask",
    "Only what your own rules allow runs. Everything else is declined without a card.",
)

#: Modes a CLI takes that its menu does not offer. A thread an agent opened stands in one when
#: the person set it as the default of that CLI (``dodaios.agent_own_mode``): it goes to the CLI
#: as it is, because the nearest rung of the menu would be another mode.
_NOT_IN_THE_MENU: Final[dict[str, tuple[PermissionMode, ...]]] = {
    "claude-cli": (_GLM[1], _DONT_ASK),
    "glm-cli": (_DONT_ASK,),
    "grok-cli": (
        PermissionMode(
            "auto",
            "Auto",
            "Runs what Grok's own safety check allows. The rest is declined.",
        ),
        _DONT_ASK,
    ),
    "codex-cli": (
        PermissionMode(
            "sandbox-only",
            "Auto, sandbox only",
            "Edits and commands run inside the working folder. What needs more is declined.",
        ),
        PermissionMode(
            "sandbox-read-only",
            "Read only",
            "Reads in a read-only sandbox. Nothing is changed.",
        ),
    ),
    "agy-cli": (
        PermissionMode(
            "default",
            "Request review",
            "Edits and commands wait for an approval card here in the chat.",
        ),
    ),
}

# The universal stance ordering: every ladder is a sub-sequence of this once
# its vendor words are translated, so a mode can be folded across runners.
_STANCE: Final[dict[str, int]] = {
    # 0 = reads only, 1 = ask first, 2 = edits yes / commands ask, 3 = all.
    "plan": 0,
    "read-only": 0,
    "ask": 1,
    "default": 1,
    "dontAsk": 1,
    "approve-for-me": 1,
    "accept-edits": 2,
    "acceptEdits": 2,
    "auto_codex": 2,
    "auto_claude": 2,
    "auto": 3,
    "full-access": 3,
    "bypassPermissions": 3,
    "skip-permissions": 3,
    "bypass": 3,
    "always_ask": 1,
    "smart": 2,
    "sandbox-read-only": 0,
    "sandbox-only": 2,
}


def _stance(runner: str, mode: str) -> int:
    # Codex's "auto" is the workspace-write sandbox (edits yes, not everything);
    # Claude Code's "auto" is its classifier (routine yes, risky asks).
    if runner == "codex-cli" and mode == "auto":
        return _STANCE["auto_codex"]
    if runner in ("claude-cli", "glm-cli", "grok-cli") and mode == "auto":
        return _STANCE["auto_claude"]
    return _STANCE.get(mode, 1)


def ladder_key(surface: str, runner: str) -> str:
    """Which ladder a session shows: the runner's own on the agent surface,
    the one Jarvis ladder on the front page's chat."""
    from dodaios.agent_chat.surface_kits import kit_for  # lazy: kits import no ladder

    return kit_for(surface).ladder or runner


def stance_of(mode: str) -> int:
    """The runner-independent stance of a mode: 0 reads only, 1 ask first,
    2 edits yes / commands ask, 3 everything. Unknown words count as "ask"."""
    return _STANCE.get((mode or "").strip(), 1)


#: Modes whose word promises more restraint than their CLI keeps in a chat: Grok
#: runs every tool there, and nothing holds Kimi to its plan.
_UNRESTRAINED: Final[frozenset[tuple[str, str]]] = frozenset(
    {("grok-cli", "default"), ("kimi-cli", "plan")}
)


#: Codex's modes that write, by what gets out of its sandbox: nothing, what the settings Codex
#: finds let out, what its own reviewer lets out.
_CODEX_SANDBOX: Final[tuple[str, ...]] = ("sandbox-only", "auto", "approve-for-me")


def _codex_rank(mode: str) -> float:
    if mode in _CODEX_SANDBOX:
        return 1 + _CODEX_SANDBOX.index(mode) / 3
    return _stance("codex-cli", mode)


def allows_more(
    runner: str, mode: str, than_runner: str, than_mode: str, *, as_picked: bool = False
) -> bool:
    """Whether ``mode`` lets an agent do more unasked than ``than_mode`` does on its ladder.

    :func:`normalize_permission` cannot always avoid that: a CLI that has no
    way to ask back in a chat has no mode that asks. ``as_picked`` measures
    against what ``than_mode`` says instead: a thread goes back to that.
    Within Codex the sandbox decides: its "Ask" has a reviewer that can let a command out.
    """
    if runner == than_runner == "codex-cli":
        return _codex_rank(mode) > _codex_rank(than_mode)

    def unasked(ladder: str, picked: str) -> int:
        return 3 if (ladder, picked) in _UNRESTRAINED else _stance(ladder, picked)

    before = _stance if as_picked else unasked
    return unasked(runner, mode) > before(than_runner, than_mode)


def permission_modes(runner: str) -> tuple[PermissionMode, ...]:
    """The ladder the composer offers for ``runner`` (or the Jarvis ladder)."""
    return _LADDERS.get(runner, _LADDERS["api"])[0]


def modes_not_in_the_menu(runner: str) -> tuple[PermissionMode, ...]:
    """What a thread of ``runner`` can stand in without the composer offering it."""
    return _NOT_IN_THE_MENU.get(runner, ())


def catalog_modes(runner: str) -> dict[str, Any]:
    """The access modes of ``runner`` as its catalog row carries them. ``other_modes``: the names
    of those a thread can stand in that nobody picks there."""
    return {
        "permission_modes": [mode.to_dict() for mode in permission_modes(runner)],
        "other_modes": [mode.to_dict() for mode in modes_not_in_the_menu(runner)],
        "default_permission_mode": default_permission(runner),
    }


def mode_label(runner: str, mode: str) -> str:
    """The name of ``mode`` as the thread's permission pill shows it, or that of Claude Code's
    word, which GLM's settings can hold too."""
    rows = (*permission_modes(runner), *modes_not_in_the_menu(runner), *_CLAUDE)
    return next((row.label for row in rows if row.id == mode), mode)


def mode_description(runner: str, mode: str) -> str:
    """What ``mode`` means in a thread of ``runner``, in one or two sentences."""
    rows = (*permission_modes(runner), *modes_not_in_the_menu(runner), *_CLAUDE)
    return next((row.description for row in rows if row.id == mode), "")


def default_permission(runner: str) -> str:
    return _LADDERS.get(runner, _LADDERS["api"])[1]


def permission_ids(runner: str) -> tuple[str, ...]:
    return tuple(m.id for m in permission_modes(runner))


def is_permission_mode(runner: str, mode: str) -> bool:
    return mode in permission_ids(runner)


#: The modes in which an agent only reads and plans.
PLAN_MODES: Final[frozenset[str]] = frozenset({"plan", "read-only"})


def is_bypass(ladder: str, mode: str) -> bool:
    """Whether ``mode`` is the top rung of ``ladder``: nothing asks there."""
    return bool(mode) and _stance(ladder, mode) >= 3


def asking_mode(ladder: str, mode: str = "bypass") -> str:
    """The mode a turn gets that asks although its thread stands in ``mode`` (``safety.bypass``):
    the lower of ``mode`` and the CLI's own that asks. For the work of an event from outside, or
    an order of a chat that asks to a thread the person opened.

    Raises ``ValueError`` when the CLI has none: it would do unasked what that chat asks about.
    """
    if not allows_more(ladder, mode, "society", "ask"):
        return mode
    asks = safest_mode(ladder)
    if allows_more(ladder, asks, "society", "ask"):
        raise ValueError(
            "This work asks before it acts, because the chat it comes from does or because it "
            "came from outside, and this coding agent cannot ask for approvals in a chat. "
            "Nothing was started. Pick one that can (Claude Code)."
        )
    return asks if allows_more(ladder, mode, ladder, asks) else mode


def safest_mode(ladder: str) -> str:
    """The lowest-stance mode of ``ladder`` that is not Plan: its "ask" rung.

    Where an approved plan goes on when the session recorded no mode to go
    back to. Never assumes the ladder's default is its lowest rung (Codex
    defaults to its ``auto`` workspace-write sandbox and Society defaults to
    ``bypass``): a thread nobody set to a wider mode must not widen because a
    field was empty.
    """
    ids = [m for m in permission_ids(ladder) if m not in PLAN_MODES]
    if not ids:
        return default_permission(ladder)
    return min(enumerate(ids), key=lambda pair: (_stance(ladder, pair[1]), pair[0]))[1]


def mode_after_plan(ladder: str, permission_mode: str, build_mode: str = "") -> str:
    """The access mode a session works in once its plan is approved.

    A session the person switched to Plan goes back to the mode its
    permission pill names: ``build_mode``, folded onto ``ladder``, or the
    ladder's lowest rung (:func:`safest_mode`) when none was recorded. A
    session that is not in Plan keeps its own mode: the agent entered plan
    mode on its own, and approving its plan must never change what the
    person picked.
    """
    mode = (permission_mode or "").strip()
    if mode and mode not in PLAN_MODES:
        return mode
    picked = (build_mode or "").strip()
    if picked:
        folded = normalize_permission(ladder, picked, source=ladder)
        if folded not in PLAN_MODES:
            return folded
    return safest_mode(ladder)


def society_mode_supported(runner: str, mode: str) -> bool:
    """Whether this transport can honor a Society mode without hidden prompts."""
    if mode == "bypass":
        return True
    if mode == "ask":
        return runner in {"brain", "codex-cli", "claude-cli", "glm-cli"}
    if mode == "always_ask":
        return runner in {"brain", "codex-cli"}
    return False


def normalize_permission(runner: str, mode: str | None, source: str = "") -> str:
    """Fold ``mode`` onto the closest mode ``runner`` accepts.

    ``source`` is the ladder ``mode`` was picked on, when it is known. The
    same word means different things on different ladders: Claude Code's and
    Codex's "auto" ask before risky actions, OpenCode's, Kimi's, Cursor's and
    the API runner's "auto" is full access. So a mode passes through only
    when ``runner`` offers it with the same stance it had on ``source``.
    Without a ``source`` a mode ``runner`` offers passes through, and a bare
    "auto" from an unknown ladder counts as the lower of its meanings. A mode
    the CLI takes beside its menu (:func:`modes_not_in_the_menu`) passes through
    when ``source`` says that it is this runner's.
    ``plan`` passes through wherever a ladder has it. Anything else (a mode
    from another runner's ladder, or the legacy ``ask``/``auto`` pair) snaps
    to the mode of the same stance, else the nearest one, the lower of two: a
    runner that can also ask takes "edits yes, commands ask" as asking. One
    that has nothing lower (Kimi has no mode that asks) gives MORE than was
    picked. A change of runner then says so in the thread and keeps the pick
    (``service.folded_access``, ``service.access_raised``).
    """
    picked = (mode or "").strip()
    ids = permission_ids(runner)
    if not picked:
        return default_permission(runner)
    origin = source if source and source != runner else ""
    if picked in ids and (not origin or _stance(origin, picked) == _stance(runner, picked)):
        return picked
    if source == runner and any(row.id == picked for row in modes_not_in_the_menu(runner)):
        return picked
    if origin:
        want = _stance(origin, picked)
    elif picked == "auto":
        want = _STANCE["auto_claude"]  # the lower meaning of a word whose ladder is unknown
    else:
        want = _STANCE.get(picked, 1)
    # Plan / read-only are only ever the target when that is what was asked
    # for: folding "ask" onto a read-only sandbox would silently take the
    # hands away.
    pool = [m for m in ids if want == 0 or _stance(runner, m) > 0]
    candidates = sorted(
        (abs(_stance(runner, m) - want), _stance(runner, m) > want, i, m)
        for i, m in enumerate(pool)
    )
    return candidates[0][3] if candidates else default_permission(runner)


__all__ = [
    "JARVIS_LADDER",
    "PLAN_MODES",
    "PermissionMode",
    "allows_more",
    "asking_mode",
    "catalog_modes",
    "default_permission",
    "is_bypass",
    "is_permission_mode",
    "ladder_key",
    "mode_after_plan",
    "mode_description",
    "mode_label",
    "modes_not_in_the_menu",
    "normalize_permission",
    "permission_ids",
    "permission_modes",
    "safest_mode",
    "society_mode_supported",
    "stance_of",
]
