"""Portable context handover across coding-agent runners and models.

When a coding thread switches provider or runner mid-conversation (for example,
moving from Claude Code on Fable 5.2 to Antigravity on Gemini 4 Neon), forks on
a CLI without headless native fork support, starts a fresh context window, or
recovers from a lost native CLI session, the target runner starts a brand-new
native conversation. Without a handover packet, that new session has no memory
of what happened earlier in the thread.

This module builds a structured, token-budgeted ``<context_handover>`` packet
from the thread's persisted event log (since the last ``/clear``):

* Short conversations transfer intact.
* Long conversations fit inside the runner's budget by prioritizing the
  original user request, the latest active plan/checklist and edited files
  across the whole thread, and the most recent turns (including partial work
  from interrupted or failed turns).
* The person's newest prompt is never truncated to make room for history.
* Runners whose prompt travels over ``argv`` (subject to the Windows 32,767
  character command-line limit) receive a compact handover budget; stdin, ACP,
  and HTTP API runners receive the full budget.
* When earlier turns are omitted on a local machine, the full formatted
  transcript is written to a private user temp file and referenced by path so
  the receiving coding agent can inspect earlier details on demand.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.agent_chat.events import make_event, plan_steps, shown_text

log = logging.getLogger(__name__)

#: Notice ``kind`` persisted whenever a thread hands its context to a fresh session.
HANDOVER_NOTICE_KIND: Final[str] = "context_handover"

#: Delimiters wrapping the handed-over context block ahead of the active user prompt.
HANDOVER_OPEN: Final[str] = "<context_handover>"
HANDOVER_CLOSE: Final[str] = "</context_handover>"

#: Default and clamped token caps (approx. 4 characters per token).
DEFAULT_TOKEN_CAP: Final[int] = 16_000
MIN_TOKEN_CAP: Final[int] = 1_024
MAX_TOKEN_CAP: Final[int] = 64_000
TOKEN_CAP_ENV: Final[str] = "DODAIOS_CONTEXT_HANDOVER_TOKEN_CAP"  # noqa: S105 - env var name
CHARS_PER_TOKEN: Final[int] = 4

#: Runners whose prompt travels on ``argv`` rather than stdin / ACP / HTTP.
#: Kept aligned with ``dodaios.agent_chat.runner_cli.plans._PLANNERS``.
ARGV_PROMPT_RUNNERS: Final[frozenset[str]] = frozenset(
    {"opencode-cli", "grok-cli", "kimi-cli", "cursor-cli", "dsh-cli", "custom-cli"}
)

#: Safe character cap for handover blocks sent over ``argv`` (leaves headroom
#: for CLI flags and the active prompt under Windows' 32,767 char command cap).
ARGV_HANDOVER_MAX_CHARS: Final[int] = 14_000
ARGV_HANDOVER_MIN_CHARS: Final[int] = 1_600

#: Default follow-up prompt when the person asks to hand over and continue immediately.
DEFAULT_CONTINUE_PROMPT: Final[str] = (
    "Continue from the handed-over context above. Pick up right where the previous "
    "agent left off without repeating completed work."
)

#: Tool-name heuristics (case-insensitive) for compact, high-signal activity digests.
_EDIT_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "edit",
        "write",
        "multiedit",
        "notebookedit",
        "editfile",
        "writefile",
        "apply_patch",
        "patch",
        "replace_file_content",
        "multi_replace_file_content",
        "write_to_file",
        "create_file",
        "str_replace_editor",
    }
)
_SHELL_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "bash",
        "runcommand",
        "run_command",
        "powershell",
        "shell",
        "exec",
        "execute_command",
        "terminal",
    }
)
_READ_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "read",
        "readfile",
        "read_file",
        "view_file",
        "glob",
        "grep",
        "searchfiles",
        "search_files",
        "grep_search",
        "find_by_name",
        "listdir",
        "list_dir",
        "ls",
    }
)
_PLAN_TOOLS: Final[frozenset[str]] = frozenset(
    {"update_plan", "todowrite", "todo_write", "taskcreate", "taskupdate"}
)

_MAX_USER_CHARS: Final[int] = 4_000
_MAX_ASSISTANT_CHARS: Final[int] = 6_000
_MAX_CMD_OUT_CHARS: Final[int] = 240
_MAX_SUBAGENT_CHARS: Final[int] = 280
_MAX_FILES_PER_TURN: Final[int] = 12
_MAX_THREAD_FILES: Final[int] = 30
_SAFE_FILENAME_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")
_ASK_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"```[ \t]*jarvis-ask[ \t]*\r?\n.*?\r?\n?```", re.DOTALL
)
_HANDOVER_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"<context_handover>.*?</context_handover>\s*", re.DOTALL
)


def _strip_handover_blocks(text: str) -> str:
    """Remove any prior ``<context_handover>`` wrappers so multi-hop switches never nest."""
    if HANDOVER_OPEN not in text:
        return text
    return _HANDOVER_BLOCK_RE.sub("", text).strip()


def token_cap() -> int:
    """Configured handover token cap, clamped to ``[MIN_TOKEN_CAP, MAX_TOKEN_CAP]``."""
    raw = os.environ.get(TOKEN_CAP_ENV, "").strip()
    if not raw:
        return DEFAULT_TOKEN_CAP
    try:
        parsed = int(raw)
    except ValueError:
        log.warning(
            "context handover: invalid %s=%r; using default %d",
            TOKEN_CAP_ENV,
            raw,
            DEFAULT_TOKEN_CAP,
        )
        return DEFAULT_TOKEN_CAP
    return max(MIN_TOKEN_CAP, min(MAX_TOKEN_CAP, parsed))


def capability_for_runner(runner: str) -> dict[str, Any]:
    """Capability descriptor advertised per runner row in the agent-chat catalog."""
    compact = runner in ARGV_PROMPT_RUNNERS
    max_tokens = (ARGV_HANDOVER_MAX_CHARS // CHARS_PER_TOKEN) if compact else token_cap()
    return {
        "supported": True,
        "mode": "compact" if compact else "full",
        "max_tokens": max_tokens,
    }


def _budget_chars(runner: str, active_prompt_chars: int, cap_tokens: int | None = None) -> int:
    full = (cap_tokens if cap_tokens is not None else token_cap()) * CHARS_PER_TOKEN
    if runner not in ARGV_PROMPT_RUNNERS:
        return full
    available = max(
        ARGV_HANDOVER_MIN_CHARS, ARGV_HANDOVER_MAX_CHARS - min(active_prompt_chars, 10_000)
    )
    return min(full, available)


def _clip(text: str, limit: int) -> str:
    clean = str(text or "").strip()
    if len(clean) <= limit:
        return clean
    if limit <= 16:
        return clean[:limit]
    return clean[: limit - 1].rstrip() + "…"


def _one_line(text: str, limit: int) -> str:
    return _clip(" ".join(str(text or "").split()), limit)


def _strip_ask_fence(text: str) -> str:
    return _ASK_FENCE_RE.sub("", text or "").strip()


def _provider_display(provider: str) -> str:
    from dodaios.agent_chat.catalog import provider_row

    pid = (provider or "").strip()
    if not pid:
        return ""
    row = provider_row(pid)
    if row is None:
        return pid
    if row.agent == "claude":
        return "Claude Code"
    if row.agent == "codex":
        return "Codex"
    return row.label or pid


def _model_display(provider: str, model: str) -> str:
    from dodaios.agent_chat import model_lists
    from dodaios.agent_chat.catalog import claude_code_models, provider_row

    mid = (model or "").strip()
    if not mid:
        return ""
    base = mid[:-4] if mid.lower().endswith("[1m]") else mid
    row = provider_row(provider)
    candidates: list[tuple[str, str]] = []
    if row is not None:
        if row.id == "claude-api":
            candidates.extend((m.id, m.label) for m in claude_code_models())
        candidates.extend((m.id, m.label) for m in row.curated_models)
        recalled = model_lists.recall(row.runner) or []
        for entry in recalled:
            eid = str(entry.get("id") or "")
            if eid:
                candidates.append((eid, str(entry.get("label") or eid)))
    for cid, label in candidates:
        if cid in (mid, base) and label:
            return label
    return mid


def seat_label(provider: str, model: str = "") -> str:
    """Human-readable label for a ``(provider, model)`` seat."""
    prov = _provider_display(provider)
    mod = _model_display(provider, model)
    if not mod:
        return prov or "previous agent"
    if not prov:
        return mod
    # Avoid redundant prefixes like "Claude Code · Claude Fable 5.2".
    first_word = prov.split()[0].lower()
    if first_word and first_word in mod.lower():
        return mod
    # Keep distinct single-brand model names crisp (e.g. "Gemini 4 Neon" on Antigravity).
    if provider == "antigravity" and mod.lower().startswith("gemini"):
        return mod
    return f"{prov} · {mod}"


@dataclass(slots=True)
class _CommandDigest:
    call_id: str
    command: str
    is_error: bool = False
    output: str = ""


@dataclass(slots=True)
class _SubagentDigest:
    agent_id: str
    description: str
    status: str = ""
    summary: str = ""


@dataclass(slots=True)
class HandoverTurn:
    """One logical conversation turn extracted from persisted agent-chat events."""

    index: int
    turn_id: str = ""
    provider: str = ""
    model: str = ""
    runner: str = ""
    user_text: str = ""
    attachment_names: list[str] = field(default_factory=list)
    steered: list[str] = field(default_factory=list)
    assistant_parts: list[str] = field(default_factory=list)
    edited_files: list[str] = field(default_factory=list)
    inspected_files: list[str] = field(default_factory=list)
    commands: list[_CommandDigest] = field(default_factory=list)
    other_tools: list[str] = field(default_factory=list)
    subagents: list[_SubagentDigest] = field(default_factory=list)
    status: str = ""
    error: str = ""

    def has_content(self) -> bool:
        return bool(
            self.user_text
            or self.steered
            or self.assistant_parts
            or self.edited_files
            or self.commands
            or self.subagents
        )


@dataclass(frozen=True, slots=True)
class HandoverPacket:
    """Rendered context handover block plus structured metadata for the timeline notice."""

    block: str
    reason: str
    from_provider: str
    from_model: str
    from_label: str
    to_provider: str
    to_model: str
    to_label: str
    turns_included: int
    turns_total: int
    omitted_turns: int
    estimated_tokens: int
    budget_tokens: int
    transcript_path: str = ""

    def apply(self, prompt: str) -> str:
        """Prepend this handover block ahead of ``prompt`` without touching ``prompt``."""
        if not prompt:
            return self.block
        return f"{self.block}\n\n{prompt}"

    @property
    def summary_text(self) -> str:
        """Plain English fallback sentence for clients that read ``notice.text``."""
        if self.from_label and self.from_label != self.to_label:
            head = f"Context handed over from {self.from_label} to {self.to_label}"
        else:
            head = f"Started a fresh context handover on {self.to_label}"
        if self.omitted_turns:
            detail = f"{self.turns_included} of {self.turns_total} turns"
        elif self.turns_included == 1:
            detail = "1 turn"
        else:
            detail = f"{self.turns_included} turns"
        return f"{head} ({detail}, ~{self.estimated_tokens:,} tokens)."

    def notice_event(self, *, turn_id: str) -> dict[str, Any]:
        """Structured ``notice`` event persisted into the thread timeline."""
        return make_event(
            "notice",
            {
                "kind": HANDOVER_NOTICE_KIND,
                "turn_id": turn_id,
                "reason": self.reason,
                "from_provider": self.from_provider,
                "from_model": self.from_model,
                "from_label": self.from_label,
                "to_provider": self.to_provider,
                "to_model": self.to_model,
                "to_label": self.to_label,
                "turns_included": self.turns_included,
                "turns_total": self.turns_total,
                "omitted_turns": self.omitted_turns,
                "estimated_tokens": self.estimated_tokens,
                "budget_tokens": self.budget_tokens,
                "text": self.summary_text,
            },
        )


def _tool_path(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    for key in ("file_path", "filePath", "target_file", "path", "TargetFile", "AbsolutePath"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _tool_command(args: Any, summary: str) -> str:
    if isinstance(args, dict):
        for key in ("command", "CommandLine", "cmd", "script"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return _one_line(val, 180)
    return _one_line(summary, 180)


def _extract_plan_steps(name: str, args: Any) -> list[dict[str, str]]:
    if not isinstance(args, dict):
        return []
    for key in ("plan", "todos", "items", "tasks"):
        raw = args.get(key)
        if isinstance(raw, list) and raw:
            steps = plan_steps(raw)
            if steps:
                return steps
    if name.lower() == "taskcreate":
        subject = str(args.get("subject") or args.get("description") or "").strip()
        if subject:
            return [{"step": _one_line(subject, 160), "status": "pending"}]
    return []


def _append_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def _record_plan_tool(
    low: str, name: str, args: Any, latest_plan: list[dict[str, str]]
) -> None:
    steps = _extract_plan_steps(name, args)
    if not steps:
        return
    if low == "taskcreate":
        latest_plan.extend(steps)
    else:
        latest_plan[:] = steps


def _record_read_tool(turn: HandoverTurn, args: Any, summary: str) -> None:
    fallback = (
        str(args.get("pattern") or args.get("query") or summary)
        if isinstance(args, dict)
        else summary
    )
    target = _tool_path(args) or _one_line(fallback, 120)
    _append_unique(turn.inspected_files, target)


def _record_tool_call(
    turn: HandoverTurn,
    payload: dict[str, Any],
    call_index: dict[str, _CommandDigest],
    all_edited: list[str],
    latest_plan: list[dict[str, str]],
) -> None:
    name = str(payload.get("name") or "").strip()
    if not name:
        return
    low = name.lower()
    args = payload.get("input")
    summary = str(payload.get("summary") or "")
    if low in _PLAN_TOOLS:
        _record_plan_tool(low, name, args, latest_plan)
    elif low in _EDIT_TOOLS:
        path = _tool_path(args) or _one_line(summary, 140)
        _append_unique(turn.edited_files, path)
        _append_unique(all_edited, path)
    elif low in _SHELL_TOOLS:
        cmd = _tool_command(args, summary)
        if cmd:
            call_id = str(payload.get("call_id") or "")
            digest = _CommandDigest(call_id=call_id, command=cmd)
            turn.commands.append(digest)
            if call_id:
                call_index[call_id] = digest
    elif low in _READ_TOOLS:
        _record_read_tool(turn, args, summary)
    else:
        detail = _one_line(summary, 100)
        entry = f"{name}({detail})" if detail else name
        if len(turn.other_tools) < 8:
            _append_unique(turn.other_tools, entry)


def _record_tool_result(
    payload: dict[str, Any],
    call_index: dict[str, _CommandDigest],
) -> None:
    call_id = str(payload.get("call_id") or "")
    digest = call_index.get(call_id)
    if digest is None:
        return
    digest.is_error = bool(payload.get("is_error"))
    raw = str(payload.get("output") or "").strip()
    if raw:
        digest.output = _one_line(raw, _MAX_CMD_OUT_CHARS if digest.is_error else 140)


def _record_subagent_event(
    turn: HandoverTurn,
    kind: str,
    payload: dict[str, Any],
    subagents_by_id: dict[str, _SubagentDigest],
) -> None:
    agent_id = str(payload.get("agent_id") or "")
    if kind == "subagent_started":
        raw_desc = (
            payload.get("description")
            or payload.get("prompt")
            or payload.get("agent_type")
            or "sub-agent"
        )
        desc = _one_line(str(raw_desc), 160)
        digest = _SubagentDigest(agent_id=agent_id, description=desc)
        turn.subagents.append(digest)
        if agent_id:
            subagents_by_id[agent_id] = digest
        return
    existing = subagents_by_id.get(agent_id)
    if existing is None:
        return
    existing.status = str(payload.get("status") or "")
    summary = str(payload.get("summary") or "").strip()
    if summary:
        existing.summary = _one_line(summary, _MAX_SUBAGENT_CHARS)


class _TurnAccumulator:
    """Folds persisted agent-chat events into logical :class:`HandoverTurn` objects."""

    def __init__(self) -> None:
        self.turns: list[HandoverTurn] = []
        self.all_edited: list[str] = []
        self.latest_plan: list[dict[str, str]] = []
        self._current: HandoverTurn | None = None
        self._calls: dict[str, _CommandDigest] = {}
        self._subagents: dict[str, _SubagentDigest] = {}

    def _ensure_turn(self) -> HandoverTurn:
        if self._current is None:
            self._current = HandoverTurn(index=len(self.turns) + 1)
            self.turns.append(self._current)
        return self._current

    def _on_user_message(self, payload: dict[str, Any]) -> None:
        text = _strip_handover_blocks(shown_text(payload).strip())
        if payload.get("steered") and self._current is not None:
            if text:
                self._current.steered.append(text)
            return
        self._current = HandoverTurn(index=len(self.turns) + 1, user_text=text)
        rows = payload.get("attachments")
        if isinstance(rows, list):
            self._current.attachment_names = [
                str(r["name"]) for r in rows if isinstance(r, dict) and r.get("name")
            ]
        self.turns.append(self._current)

    def _on_turn_started(self, payload: dict[str, Any]) -> None:
        turn = self._ensure_turn()
        if turn.turn_id:
            self._current = HandoverTurn(index=len(self.turns) + 1)
            self.turns.append(self._current)
            turn = self._current
        turn.turn_id = str(payload.get("turn_id") or "")
        turn.provider = str(payload.get("provider") or "")
        turn.model = str(payload.get("model") or "")
        turn.runner = str(payload.get("runner") or "")

    def _on_turn_finished(self, payload: dict[str, Any]) -> None:
        if self._current is None:
            return
        self._current.status = str(payload.get("status") or "")
        err = str(payload.get("error") or "").strip()
        if err:
            self._current.error = _one_line(err, 240)
        self._current = None

    def fold(self, event: dict[str, Any]) -> None:
        kind = str(event.get("kind") or "")
        raw_payload = event.get("payload")
        payload = raw_payload if isinstance(raw_payload, dict) else {}
        if payload.get("agent_id") and kind not in ("subagent_started", "subagent_finished"):
            return
        if kind == "user_message":
            self._on_user_message(payload)
        elif kind == "turn_started":
            self._on_turn_started(payload)
        elif kind == "assistant_text":
            text = _strip_ask_fence(str(payload.get("text") or ""))
            if text:
                self._ensure_turn().assistant_parts.append(text)
        elif kind == "tool_call":
            _record_tool_call(
                self._ensure_turn(), payload, self._calls, self.all_edited, self.latest_plan
            )
        elif kind == "tool_result":
            _record_tool_result(payload, self._calls)
        elif kind in ("subagent_started", "subagent_finished"):
            _record_subagent_event(self._ensure_turn(), kind, payload, self._subagents)
        elif kind == "turn_finished":
            self._on_turn_finished(payload)


def extract_turns(
    events: Sequence[dict[str, Any]],
) -> tuple[list[HandoverTurn], list[str], list[dict[str, str]]]:
    """Fold persisted events into logical turns, all edited files, and latest plan."""
    acc = _TurnAccumulator()
    for event in events:
        acc.fold(event)
    filtered = [t for t in acc.turns if t.has_content()]
    for idx, turn in enumerate(filtered, start=1):
        turn.index = idx
    return filtered, acc.all_edited, acc.latest_plan


def has_prior_context(events: Sequence[dict[str, Any]]) -> bool:
    """Whether ``events`` holds at least one meaningful earlier turn to hand over."""
    turns, _, _ = extract_turns(events)
    return bool(turns)


def last_turn_seat(events: Sequence[dict[str, Any]]) -> tuple[str, str, str]:
    """``(provider, model, runner)`` of the newest ``turn_started`` event, or empty strings."""
    for event in reversed(events):
        if event.get("kind") != "turn_started":
            continue
        payload = event.get("payload") or {}
        if isinstance(payload, dict):
            return (
                str(payload.get("provider") or ""),
                str(payload.get("model") or ""),
                str(payload.get("runner") or ""),
            )
    return "", "", ""


def _render_turn(
    turn: HandoverTurn,
    *,
    max_user: int = _MAX_USER_CHARS,
    max_assistant: int = _MAX_ASSISTANT_CHARS,
) -> str:
    seat = seat_label(turn.provider, turn.model) if (turn.provider or turn.model) else ""
    heading = f"### Turn {turn.index}" + (f" ({seat})" if seat else "")
    if turn.status in ("cancelled", "error"):
        heading += f" [{turn.status}]"
    lines = [heading]

    if turn.user_text:
        lines.append(f"**User:** {_clip(turn.user_text, max_user)}")
    if turn.attachment_names:
        lines.append(f"**Attachments:** {', '.join(turn.attachment_names[:8])}")
    for note in turn.steered:
        lines.append(f"**User (mid-turn):** {_clip(note, 800)}")

    activity = _render_activity(turn)
    if activity:
        lines.append("**Activity:**")
        lines.extend(f"- {item}" for item in activity)

    if turn.assistant_parts:
        reply = "\n\n".join(turn.assistant_parts)
        lines.append(f"**Assistant:** {_clip(reply, max_assistant)}")
    if turn.status == "error" and turn.error:
        lines.append(f"**Turn error:** {turn.error}")
    return "\n".join(lines)


def _render_activity(turn: HandoverTurn) -> list[str]:
    out: list[str] = []
    if turn.edited_files:
        shown = turn.edited_files[:_MAX_FILES_PER_TURN]
        extra = len(turn.edited_files) - len(shown)
        suffix = f" (+{extra} more)" if extra > 0 else ""
        out.append(f"Edited files: {', '.join(shown)}{suffix}")
    for cmd in turn.commands[-8:]:
        status = "failed" if cmd.is_error else "ok"
        line = f"Command `{cmd.command}` -> {status}"
        if cmd.output and (cmd.is_error or len(cmd.output) <= 120):
            line += f": {cmd.output}"
        out.append(line)
    if len(turn.commands) > 8:
        out.append(f"({len(turn.commands) - 8} earlier commands in this turn omitted)")
    for sub in turn.subagents[:6]:
        state = sub.status or "ran"
        line = f"Sub-agent ({state}): {sub.description}"
        if sub.summary:
            line += f" — {sub.summary}"
        out.append(line)
    if turn.inspected_files:
        shown = turn.inspected_files[:8]
        extra = len(turn.inspected_files) - len(shown)
        suffix = f" (+{extra} more)" if extra > 0 else ""
        out.append(f"Inspected: {', '.join(shown)}{suffix}")
    if turn.other_tools:
        out.append(f"Tools: {', '.join(turn.other_tools[:6])}")
    return out


def _render_thread_summary(all_edited: list[str], latest_plan: list[dict[str, str]]) -> str:
    sections: list[str] = []
    if all_edited:
        shown = all_edited[:_MAX_THREAD_FILES]
        extra = len(all_edited) - len(shown)
        suffix = f" (+{extra} more)" if extra > 0 else ""
        sections.append(f"Files modified earlier in this thread: {', '.join(shown)}{suffix}")
    if latest_plan:
        marks = {"completed": "[x]", "in_progress": "[~]", "pending": "[ ]"}
        plan_lines = [
            f"- {marks.get(item.get('status', 'pending'), '[ ]')} {item.get('step', '')}"
            for item in latest_plan[:15]
            if item.get("step")
        ]
        if plan_lines:
            sections.append("Latest task checklist:\n" + "\n".join(plan_lines))
    return "\n\n".join(sections)


def _select_rendered_turns(
    turns: list[HandoverTurn], budget: int
) -> tuple[list[tuple[int, str]], int]:
    """Select turns fitting inside ``budget`` characters: first turn + newest turns."""
    rendered = [(t.index, _render_turn(t)) for t in turns]
    total_chars = sum(len(block) for _, block in rendered) + 2 * max(0, len(rendered) - 1)
    if total_chars <= budget:
        return rendered, 0

    selected: dict[int, str] = {}
    used = 0

    # Always reserve room for the newest turn first so recent context is never dropped.
    newest_idx, newest_block = rendered[-1]
    if len(newest_block) > budget:
        newest_block = _clip(newest_block, max(400, budget))
    selected[newest_idx] = newest_block
    used += len(newest_block)

    # Preserve the original user request (Turn 1) when there is room.
    if len(turns) > 1:
        first_idx, first_block = rendered[0]
        first_cap = max(600, budget // 4)
        if len(first_block) > first_cap:
            half = first_cap // 2
            first_block = _render_turn(turns[0], max_user=half, max_assistant=half)
            first_block = _clip(first_block, first_cap)
        if used + len(first_block) + 80 <= budget:
            selected[first_idx] = first_block
            used += len(first_block) + 2

    # Walk backward from the second-newest turn to fill the remaining budget.
    for idx, block in reversed(rendered[1:-1]):
        if used + len(block) + 2 > budget:
            break
        selected[idx] = block
        used += len(block) + 2

    ordered = [(idx, selected[idx]) for idx in sorted(selected)]
    omitted = len(turns) - len(ordered)
    return ordered, omitted


def _write_overflow_transcript(session_id: str, turns: list[HandoverTurn]) -> str:
    """Persist the full formatted transcript to a private user temp file for on-demand reads."""
    if not session_id:
        return ""
    try:
        from dodaios.core.private_tmp import private_temp_folder

        safe = _SAFE_FILENAME_RE.sub("_", session_id)[:64] or "thread"
        folder = private_temp_folder("dodaios-context-handover")
        target = folder / f"{safe}.md"
        tmp = folder / f"{safe}.{os.getpid()}.tmp"
        body = "\n\n".join(_render_turn(t, max_user=16_000, max_assistant=16_000) for t in turns)
        header = f"# Full Thread Transcript ({len(turns)} turns)\n\n"
        tmp.write_text(f"{header}{body}\n", encoding="utf-8")
        os.replace(tmp, target)
        return str(target)
    except OSError as exc:
        log.warning(
            "context handover: could not save overflow transcript for %s (%s)", session_id, exc
        )
        return ""


def _format_transcript_sections(
    selected: list[tuple[int, str]],
    *,
    omitted: int,
    transcript_path: str,
    total_turns: int,
) -> str:
    """Join selected turn blocks and mark any gap where middle turns were omitted."""
    parts: list[str] = []
    prev_idx = 0
    for idx, block in selected:
        if prev_idx and idx > prev_idx + 1:
            gap = idx - prev_idx - 1
            parts.append(f"[… {gap} earlier turn{'s' if gap != 1 else ''} omitted to fit budget …]")
        elif not prev_idx and idx > 1:
            gap = idx - 1
            parts.append(f"[… {gap} earlier turn{'s' if gap != 1 else ''} omitted to fit budget …]")
        parts.append(block)
        prev_idx = idx
    if omitted > 0 and transcript_path:
        parts.append(
            f"Full unabridged transcript of all {total_turns} turns is saved at "
            f"`{transcript_path}` — read it on demand if you need earlier details."
        )
    return "\n\n".join(parts)


def build_handover(
    history: Sequence[dict[str, Any]],
    *,
    to_provider: str,
    to_model: str,
    runner: str,
    active_prompt: str,
    cwd: str = "",
    session_id: str = "",
    reason: str = "",
    local: bool = True,
    cap_tokens: int | None = None,
) -> HandoverPacket | None:
    """Build a budgeted :class:`HandoverPacket` from ``history``, or ``None`` if empty."""
    turns, all_edited, latest_plan = extract_turns(history)
    if not turns:
        return None

    from_provider, from_model, _ = last_turn_seat(history)
    from_label = seat_label(from_provider, from_model) if (from_provider or from_model) else ""
    to_label = seat_label(to_provider, to_model)
    resolved_reason = reason or (
        "provider_switch"
        if from_provider and from_provider != to_provider
        else "fresh_session"
    )

    budget = _budget_chars(runner, len(active_prompt or ""), cap_tokens=cap_tokens)
    header_lines = [
        (
            f"This coding thread was handed over from {from_label} to {to_label}."
            if from_label and from_label != to_label
            else f"This coding thread is continuing in a fresh context window on {to_label}."
        ),
        "Continue seamlessly from the prior conversation below. Do not repeat completed work; "
        "inspect workspace files directly when you need exact current contents.",
    ]
    if cwd:
        header_lines.insert(1, f"Working directory: {cwd}")
    header = "\n".join(header_lines)
    summary = _render_thread_summary(all_edited, latest_plan)

    overhead = len(HANDOVER_OPEN) + len(HANDOVER_CLOSE) + len(header) + len(summary) + 180
    turns_budget = max(800, budget - overhead)
    selected, omitted = _select_rendered_turns(turns, turns_budget)
    transcript_path = (
        _write_overflow_transcript(session_id, turns) if omitted > 0 and local else ""
    )
    body = _format_transcript_sections(
        selected,
        omitted=omitted,
        transcript_path=transcript_path,
        total_turns=len(turns),
    )

    sections = [header]
    if summary:
        sections.append(summary)
    sections.append(f"## Prior Conversation ({len(selected)}/{len(turns)} turns)\n\n{body}")
    block = f"{HANDOVER_OPEN}\n" + "\n\n".join(sections) + f"\n{HANDOVER_CLOSE}"
    # Recorded text must not close a history wrapper the caller puts this
    # block inside (``thread_handoff``'s ``<conversation_so_far>``).
    block = block.replace("</conversation_so_far>", "</ conversation_so_far>")
    est_tokens = max(1, (len(block) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN)
    return HandoverPacket(
        block=block,
        reason=resolved_reason,
        from_provider=from_provider,
        from_model=from_model,
        from_label=from_label,
        to_provider=to_provider,
        to_model=to_model,
        to_label=to_label,
        turns_included=len(selected),
        turns_total=len(turns),
        omitted_turns=omitted,
        estimated_tokens=est_tokens,
        budget_tokens=max(1, budget // CHARS_PER_TOKEN),
        transcript_path=transcript_path,
    )


def should_hand_over_cli(
    session: Any,
    history: Sequence[dict[str, Any]],
    *,
    resume: str | None,
    identity: bool,
    continuation: bool,
    user_text: str,
) -> bool:
    """Whether a fresh coding-thread CLI/ACP turn should carry a handover packet."""
    if identity or continuation or resume:
        return False
    if getattr(session, "surface", "") != "agent":
        return False
    if (user_text or "").lstrip().startswith("/"):
        return False
    return has_prior_context(history)


__all__ = [
    "ARGV_HANDOVER_MAX_CHARS",
    "ARGV_PROMPT_RUNNERS",
    "DEFAULT_CONTINUE_PROMPT",
    "DEFAULT_TOKEN_CAP",
    "HANDOVER_CLOSE",
    "HANDOVER_NOTICE_KIND",
    "HANDOVER_OPEN",
    "HandoverPacket",
    "HandoverTurn",
    "MAX_TOKEN_CAP",
    "MIN_TOKEN_CAP",
    "TOKEN_CAP_ENV",
    "build_handover",
    "capability_for_runner",
    "extract_turns",
    "has_prior_context",
    "last_turn_seat",
    "seat_label",
    "should_hand_over_cli",
    "token_cap",
]
