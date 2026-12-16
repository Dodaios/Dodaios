"""Asynchronous read-only prompt synthesizer for coding-agent briefs.

Instead of asking a live voice model to write a brief blind into a tool
argument (and patching failures with regex templates), this module runs a
bounded read-only research loop using the configured Tool/Quality writer seat
(``dodaios.agentic_ide.writer``). It reads the real files, checks, glossary,
and conversation context, then either:

* emits a concise, grounded :class:`BriefDraft` ready to send, or
* returns 1-2 concrete clarification questions when a real product or scope
  decision cannot be answered from the repository or conversation.

When no writer qualifies or the budget expires, it falls back cleanly to the
cleaned request with zero boilerplate templates.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Final, Literal
from uuid import uuid4

from dodaios.briefs import done, field_terms, glossary, profiles, repo_facts
from dodaios.briefs import settings as settings_module
from dodaios.briefs.model import BriefDraft, Recipient
from dodaios.briefs.repo_reader import REPO_TOOL_SCHEMAS, RepoReader
from dodaios.core.agent_brief import CHANGE_EVIDENCE
from dodaios.core.brief_wishes import read_wishes
from dodaios.core.protocols import BrainMessage, BrainRequest

__all__ = [
    "DEFAULT_MAX_ROUNDS",
    "DEFAULT_TIMEOUT_S",
    "ClarificationQuestion",
    "SynthesisInput",
    "SynthesisResult",
    "synthesize",
]

log = logging.getLogger(__name__)

DEFAULT_MAX_ROUNDS: Final[int] = 4
DEFAULT_TIMEOUT_S: Final[float] = 12.0
_MAX_QUESTIONS: Final[int] = 2
_MAX_CONVERSATION_TURNS: Final[int] = 8
_MAX_TURN_CHARS: Final[int] = 600
_MAX_ATTACHMENT_CHARS: Final[int] = 1_500

_DONE_SPLIT_RE = re.compile(r"(?im)^\s*(?:#{1,3}\s*)?done\s+when\s*:?\s*")

_TERMINAL_TOOL_SCHEMAS: Final[tuple[dict[str, Any], ...]] = (
    {
        "name": "emit_brief",
        "description": (
            "Emit the finished, concise work order for the coding agent once you "
            "have verified the relevant files and facts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": (
                        "Outcome and why (1-2 sentences), grounded facts from files you "
                        "read (paths, symbols, observed vs. expected), and only limits "
                        "the person asked for. No boilerplate or step-by-step script."
                    ),
                },
                "context": {
                    "type": "string",
                    "description": (
                        "Optional extra context the agent cannot see in the repo "
                        "(decisions from conversation, verbatim error text, screenshots)."
                    ),
                },
                "criteria": {
                    "type": "string",
                    "description": (
                        "Concrete, verifiable done-when condition for THIS task "
                        "(specific test, behavior, or project check). Empty for pure questions."
                    ),
                },
                "resolved_words": {
                    "type": "array",
                    "description": (
                        "Short names (<= 4 words) from the person's speech mapped to real "
                        "code concepts, remembered for this project."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "said": {"type": "string"},
                            "means": {"type": "string"},
                        },
                        "required": ["said", "means"],
                    },
                },
            },
            "required": ["task"],
        },
    },
    {
        "name": "ask_clarification",
        "description": (
            "Ask 1-2 short, concrete questions ONLY when a genuine product, design, "
            "or scope decision cannot be answered from the repository or conversation "
            "and would materially change the work. Never ask for clear bugs or routine tasks."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 2,
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string"},
                            "options": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "recommended": {"type": "string"},
                        },
                        "required": ["question"],
                    },
                },
            },
            "required": ["questions"],
        },
    },
)

_SYSTEM_PROMPT: Final[str] = (
    "You synthesize a concise, high-signal work order for an autonomous coding agent "
    "from a person's spoken or typed request.\n\n"
    "Workflow:\n"
    "1. When a repository is available and the request touches existing code, UI, or a bug, "
    "inspect the real files first with find_files, search_code, read_file, or git_context. "
    "Anchor the brief in real file paths and symbols you actually read — never guess paths.\n"
    "2. Only if a genuine product, design, or scope decision cannot be settled from the code "
    "or conversation and would materially change the implementation, call ask_clarification "
    "with 1-2 short questions and a clear recommended default. For clear bugs or routine tasks, "
    "never ask — call emit_brief directly.\n"
    "3. Otherwise call emit_brief.\n\n"
    "Writing rules for emit_brief:\n"
    "- Write in English unless the person's standing wishes specify another language.\n"
    "- Lead with the desired outcome and why it matters (1-2 sentences).\n"
    "- Include only what the agent cannot infer: real starting files/symbols you read, "
    "observed vs. expected behavior, verbatim errors, and decisions from the conversation.\n"
    "- Replace any conversation pointer ('that thing from earlier', 'option 2') with the "
    "actual fact.\n"
    "- State goals and constraints, never a step-by-step procedure or prescribed fix. "
    "Mark any hunch as an unverified hypothesis.\n"
    "- Give a concrete, task-specific done-when check in criteria (using project checks when "
    "relevant); never write generic filler like 'tests pass' or 'exercise the case before and "
    "after'.\n"
    f"- {CHANGE_EVIDENCE}\n"
    "- By default a change ends reviewed, tested, committed, pushed, and merged; add git limits "
    "or read-only limits ONLY when the person or their standing wishes explicitly asked for them.\n"
    "- Keep it lean (usually 5-15 lines). Do not repeat standing agent rules, role costumes, "
    "or raw speech filler."
)


def _system_prompt() -> str:
    """The writer's rules, with naming the person's field of work when that is switched on."""
    if not settings_module.current().field_terms:
        return _SYSTEM_PROMPT
    return f"{_SYSTEM_PROMPT}\n- {field_terms.WRITER_RULE}"


@dataclass(frozen=True, slots=True)
class ClarificationQuestion:
    """One short question posed back to the person before starting an agent."""

    question: str
    options: tuple[str, ...] = ()
    recommended: str = ""

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"question": self.question}
        if self.options:
            out["options"] = list(self.options)
        if self.recommended:
            out["recommended"] = self.recommended
        return out


@dataclass(frozen=True, slots=True)
class SynthesisInput:
    """Everything the synthesizer knows about a request before reading the repo."""

    request: str
    folder: str = ""
    recipient: Recipient = field(default_factory=Recipient)
    conversation: tuple[tuple[str, str], ...] = ()
    attachments: tuple[str, ...] = ()
    wishes: str = ""


@dataclass(frozen=True, slots=True)
class SynthesisResult:
    """Outcome of one synthesis run."""

    status: Literal["ready", "needs_clarification", "fallback"]
    draft: BriefDraft | None = None
    questions: tuple[ClarificationQuestion, ...] = ()
    resolved_words: tuple[dict[str, str], ...] = ()
    files_read: tuple[str, ...] = ()
    writer: str = ""
    elapsed_s: float = 0.0
    note: str = ""


def _seed_context(spec: SynthesisInput) -> tuple[list[str], list[glossary.Entry], str]:
    """Blocking fast pre-reads: project checks, glossary matches, and wishes."""
    checks: list[str] = []
    entries: list[glossary.Entry] = []
    if spec.folder:
        try:
            checks = repo_facts.house_checks(spec.folder)
        except Exception:  # noqa: BLE001  # broad-except: repo check discovery is optional context
            log.debug("brief synthesizer: house_checks skipped", exc_info=True)
        try:
            entries = glossary.lookup(spec.folder, spec.request, count=False)
        except Exception:  # noqa: BLE001  # broad-except: glossary read is optional context
            log.debug("brief synthesizer: glossary lookup skipped", exc_info=True)
    wishes = spec.wishes.strip() if spec.wishes else read_wishes()
    return checks, entries, wishes


def _build_user_prompt(
    spec: SynthesisInput,
    *,
    checks: list[str],
    entries: list[glossary.Entry],
    wishes: str,
    repo_available: bool,
) -> str:
    """Assemble the initial user message for the synthesizer."""
    parts: list[str] = []
    profile = profiles.profile_for(spec.recipient.cli, spec.recipient.model)
    if profile is not profiles.NEUTRAL:
        notes = "; ".join(profile.writer_notes)
        parts.append(f"RECIPIENT ({profile.label}): {notes}")
    if spec.folder:
        availability = "available" if repo_available else "unavailable"
        parts.append(f"REPOSITORY: {spec.folder} (read-only tools {availability})")
    if checks:
        parts.append("PROJECT CHECKS:\n" + "\n".join(f"- {cmd}" for cmd in checks))
    if entries:
        lines = [f"- '{e.said}' -> {e.means}" for e in entries]
        parts.append("PROJECT GLOSSARY:\n" + "\n".join(lines))
    field_section = field_terms.reading_for(spec.request).for_writer()
    if field_section:
        parts.append(field_section)
    if spec.attachments:
        clipped = [a.strip()[:_MAX_ATTACHMENT_CHARS] for a in spec.attachments if a and a.strip()]
        if clipped:
            parts.append("ATTACHMENTS / SCREEN CONTEXT:\n" + "\n---\n".join(clipped))
    if spec.conversation:
        recent = spec.conversation[-_MAX_CONVERSATION_TURNS:]
        turns = [
            f"{role}: {' '.join(text.split())[:_MAX_TURN_CHARS]}"
            for role, text in recent
            if text.strip()
        ]
        if turns:
            parts.append("RECENT CONVERSATION (agent will not see this):\n" + "\n".join(turns))
    if wishes:
        parts.append("STANDING BRIEF WISHES (win over defaults):\n" + wishes)
    parts.append("PERSON'S REQUEST:\n" + spec.request.strip())
    return "\n\n".join(parts)


async def _stream_once(
    brain: Any,
    messages: list[BrainMessage],
    tools: tuple[dict[str, Any], ...],
) -> tuple[str, list[dict[str, Any]]]:
    """Consume one streaming completion from ``brain`` and collect text + tool calls."""
    request = BrainRequest(
        messages=tuple(messages),
        tools=tools,
        system=_system_prompt(),
        temperature=0.2,
        max_tokens=2048,
        stream=True,
        reasoning_effort="low",
    )
    chunks: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    async for delta in brain.complete(request):
        if delta.content:
            chunks.append(delta.content)
        if delta.tool_call:
            tool_calls.append(dict(delta.tool_call))
    return "".join(chunks).strip(), tool_calls


def _parse_resolved(raw: Any) -> tuple[dict[str, str], ...]:
    if not isinstance(raw, list):
        return ()
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        said = str(item.get("said") or "").strip()
        means = str(item.get("means") or "").strip()
        if said and means and len(said.split()) <= 4:
            out.append({"said": said, "means": means})
    return tuple(out)


def _parse_questions(raw: Any) -> tuple[ClarificationQuestion, ...]:
    if not isinstance(raw, list):
        return ()
    out: list[ClarificationQuestion] = []
    for item in raw[:_MAX_QUESTIONS]:
        if not isinstance(item, dict):
            continue
        q = str(item.get("question") or "").strip()
        if not q:
            continue
        opts_raw = item.get("options")
        opts = (
            tuple(str(o).strip() for o in opts_raw if str(o).strip())
            if isinstance(opts_raw, list)
            else ()
        )
        rec = str(item.get("recommended") or "").strip()
        out.append(ClarificationQuestion(question=q, options=opts, recommended=rec))
    return tuple(out)


def _parse_plain_text_draft(text: str) -> BriefDraft | None:
    """Turn a non-tool text reply (JSON or Markdown) into a :class:`BriefDraft`."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        cleaned = re.sub(
            r"^```(?:json|markdown|md)?\s*|\s*```$", "", cleaned, flags=re.I | re.S
        ).strip()
    if cleaned.startswith("{"):
        try:
            payload = json.loads(cleaned)
        except ValueError:
            log.debug("brief synthesizer: brace-prefixed reply was not JSON; parsing as markdown")
            payload = None
        if isinstance(payload, dict) and str(payload.get("task") or "").strip():
            return BriefDraft(
                task=str(payload["task"]).strip(),
                context=str(payload.get("context") or "").strip(),
                criteria=str(payload.get("criteria") or "").strip(),
            )
    parts = _DONE_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(parts) == 2 and parts[0].strip():
        return BriefDraft(task=parts[0].strip(), criteria=parts[1].strip())
    criteria = done.done_part(cleaned)
    return BriefDraft(task=cleaned, criteria=criteria if criteria and criteria != cleaned else "")


def _assistant_tool_message(text: str, tool_calls: list[dict[str, Any]]) -> BrainMessage:
    """Format assistant tool calls the same way ``tool_use_loop`` does."""
    blocks: list[dict[str, Any]] = []
    if text:
        blocks.append({"type": "text", "text": text})
    for tc in tool_calls:
        part: dict[str, Any] = {
            "type": "tool_use",
            "id": tc.get("id") or f"call_{uuid4().hex[:8]}",
            "name": tc.get("name") or "",
            "input": tc.get("input") if isinstance(tc.get("input"), dict) else {},
        }
        if tc.get("thought_signature"):
            part["thought_signature"] = tc["thought_signature"]
        blocks.append(part)
    return BrainMessage(role="assistant", content=blocks)


def _tool_result_message(call_id: str, name: str, output: str) -> BrainMessage:
    return BrainMessage(
        role="tool",
        content=[{"type": "tool_result", "tool_use_id": call_id, "content": output}],
        tool_call_id=call_id,
        name=name,
    )


def _terminal_result(
    tool_calls: list[dict[str, Any]],
    reader: RepoReader,
    writer_label: str,
    started_at: float,
) -> SynthesisResult | None:
    """Return a finished ``SynthesisResult`` for ``emit_brief`` or ``ask_clarification``."""
    for tc in tool_calls:
        name = str(tc.get("name") or "")
        raw_input = tc.get("input")
        args: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
        if name == "emit_brief":
            task = str(args.get("task") or "").strip()
            if task:
                return SynthesisResult(
                    status="ready",
                    draft=BriefDraft(
                        task=task,
                        context=str(args.get("context") or "").strip(),
                        criteria=str(args.get("criteria") or "").strip(),
                    ),
                    resolved_words=_parse_resolved(args.get("resolved_words")),
                    files_read=tuple(reader.files_read),
                    writer=writer_label,
                    elapsed_s=round(time.monotonic() - started_at, 3),
                )
        elif name == "ask_clarification":
            questions = _parse_questions(args.get("questions"))
            if questions:
                return SynthesisResult(
                    status="needs_clarification",
                    questions=questions,
                    files_read=tuple(reader.files_read),
                    writer=writer_label,
                    elapsed_s=round(time.monotonic() - started_at, 3),
                )
    return None


async def _run_loop(
    brain: Any,
    writer_label: str,
    reader: RepoReader,
    initial_prompt: str,
    *,
    max_rounds: int,
    started_at: float,
) -> SynthesisResult | None:
    """Execute the bounded read-only tool loop until emit_brief or ask_clarification."""
    tools = (
        (*REPO_TOOL_SCHEMAS, *_TERMINAL_TOOL_SCHEMAS)
        if reader.available
        else _TERMINAL_TOOL_SCHEMAS
    )
    messages: list[BrainMessage] = [BrainMessage(role="user", content=initial_prompt)]

    for _ in range(max(1, max_rounds)):
        text, tool_calls = await _stream_once(brain, messages, tools)
        if not tool_calls:
            draft = _parse_plain_text_draft(text)
            if draft is None:
                return None
            return SynthesisResult(
                status="ready",
                draft=draft,
                files_read=tuple(reader.files_read),
                writer=writer_label,
                elapsed_s=round(time.monotonic() - started_at, 3),
            )

        finished = _terminal_result(tool_calls, reader, writer_label, started_at)
        if finished is not None:
            return finished

        # Normalize IDs before appending so assistant and tool messages pair cleanly.
        paired = [
            {**tc, "id": tc.get("id") or f"call_{uuid4().hex[:8]}"}
            for tc in tool_calls
        ]
        messages.append(_assistant_tool_message(text, paired))
        for tc in paired:
            tool_name = str(tc.get("name") or "")
            raw_input = tc.get("input")
            tool_args: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
            output = await asyncio.to_thread(reader.execute, tool_name, tool_args)
            messages.append(_tool_result_message(str(tc["id"]), tool_name, output))

    # Max research rounds reached: ask once without tools to finalize from gathered facts.
    messages.append(
        BrainMessage(
            role="user",
            content=(
                "Write the final concise coding-agent brief now from the facts you read "
                "(outcome, grounded files/symbols, concrete Done when). No preamble."
            ),
        )
    )
    final_text, _ = await _stream_once(brain, messages, ())
    draft = _parse_plain_text_draft(final_text)
    if draft is None:
        return None
    return SynthesisResult(
        status="ready",
        draft=draft,
        files_read=tuple(reader.files_read),
        writer=writer_label,
        elapsed_s=round(time.monotonic() - started_at, 3),
    )


def _fallback(spec: SynthesisInput, *, started_at: float, note: str) -> SynthesisResult:
    cleaned = " ".join((spec.request or "").split()).strip()
    return SynthesisResult(
        status="fallback",
        draft=BriefDraft(task=cleaned),
        writer="fallback",
        elapsed_s=round(time.monotonic() - started_at, 3),
        note=note,
    )


def _resolve_default_writer(timeout_s: float) -> tuple[Any | None, str]:
    from dodaios.agentic_ide.writer import resolve_writer

    return resolve_writer(cli_timeout_s=timeout_s)


def _resolve_rescue(timeout_s: float, exclude: str) -> tuple[Any | None, str]:
    from dodaios.agentic_ide.writer import resolve_rescue_writer

    return resolve_rescue_writer(cli_timeout_s=timeout_s, exclude=(exclude,))


async def synthesize(
    spec: SynthesisInput,
    *,
    brain: Any | None = None,
    writer_label: str = "",
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
) -> SynthesisResult:
    """Synthesize a concise, repo-grounded brief asynchronously.

    Uses ``dodaios.agentic_ide.writer`` (``tool_model`` -> ``api`` -> ``subscription``)
    when ``brain`` is not supplied. Never raises: any timeout or provider error
    falls back cleanly to the plain request with zero canned boilerplate.
    """
    started_at = time.monotonic()
    if not (spec.request or "").strip():
        return _fallback(spec, started_at=started_at, note="empty request")

    checks, entries, wishes = await asyncio.to_thread(_seed_context, spec)
    reader = RepoReader(spec.folder)
    initial_prompt = _build_user_prompt(
        spec,
        checks=checks,
        entries=entries,
        wishes=wishes,
        repo_available=reader.available,
    )

    if brain is not None:
        candidates: list[tuple[Any, str]] = [(brain, writer_label or "injected")]
    else:
        primary, source = await asyncio.to_thread(_resolve_default_writer, timeout_s)
        if primary is None:
            return _fallback(spec, started_at=started_at, note="no writer configured")
        candidates = [(primary, source)]

    deadline = started_at + max(1.0, float(timeout_s))
    last_error = ""
    tried_sources: list[str] = []

    while candidates:
        current_brain, label = candidates.pop(0)
        tried_sources.append(label)
        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            last_error = "timeout"
            break
        try:
            outcome = await asyncio.wait_for(
                _run_loop(
                    current_brain,
                    label,
                    reader,
                    initial_prompt,
                    max_rounds=max_rounds,
                    started_at=started_at,
                ),
                timeout=remaining,
            )
            if outcome is not None:
                return outcome
            last_error = "empty output"
        except TimeoutError:
            last_error = "timeout"
            log.info("brief synthesizer: writer %s timed out after %.1fs", label, timeout_s)
            break
        except Exception as exc:  # noqa: BLE001  # broad-except: plugin boundary crosses to rescue/fallback
            last_error = type(exc).__name__
            log.warning(
                "brief synthesizer: writer %s failed (%s)", label, last_error, exc_info=True
            )
            if brain is None and len(tried_sources) == 1:
                rescue_remaining = deadline - time.monotonic()
                if rescue_remaining > 1.0:
                    rescue, rescue_label = await asyncio.to_thread(
                        _resolve_rescue, rescue_remaining, label
                    )
                    if rescue is not None:
                        candidates.append((rescue, rescue_label))

    return _fallback(spec, started_at=started_at, note=last_error or "fallback")
