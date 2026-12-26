"""Shared pre-session and mid-session confirmation bridges for provider-cloud turns.

Maps provider-cloud prompts (interactive CLI startup prompts, environment
selection/provisioning, MCP elicitations, host dialogs and plan approvals)
onto Dodaios's native thread approval and question cards so users can confirm
or decline directly inside the Dodaios UI across desktop, web and mobile.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import PLAN_MODES, ladder_key, mode_after_plan
from dodaios.agent_chat.questions import (
    CANCELLED,
    DEFAULTED,
    DELEGATOR,
    DELEGATOR_NOTE,
    MAX_QUESTIONS,
    SINGLE,
    TEXT,
    QuestionAnswer,
    QuestionOption,
    QuestionSpec,
    as_line,
)

log = logging.getLogger("dodaios.agent_chat.runner_cli.cloud_prompts")

_YN_PROMPT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\[(?:y/n|Y/n|y/N|yes/no)\]|\((?:y/n|Y/n|y/N|yes/no)\))\s*:?\s*$",
    re.IGNORECASE,
)
_ENTER_PROMPT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:press|hit)\s+(?:enter|return)(?:\s+to\s+[^\n]{1,60})?\s*:?\s*$",
    re.IGNORECASE,
)
_MENU_OPTION_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?P<cursor>[❯›>*])?\s*(?:(?P<num>\d+)\s*[.)]\s+)?(?P<label>.+?)\s*$"
)
_BOX_BORDER_RE: Final[re.Pattern[str]] = re.compile(r"^[\s─━═┌┐└┘├┤┬┴┼╭╮╰╯│┃╔╗╚╝╠╣╦╩╬\-=_]+$")
_YES_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:yes\b|y\b|proceed\b|continue\b|allow\b|trust\b|confirm\b|accept\b|ok\b)",
    re.IGNORECASE,
)
_NO_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:no\b|n\b|exit\b|cancel\b|deny\b|decline\b|abort\b|reject\b|quit\b|don't\b|do not\b)",
    re.IGNORECASE,
)
_INTERACTIVE_HINT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:enter to confirm|esc to cancel|use arrow|↑/↓|select an option|"
    r"do you trust|trust (?:the )?files|trust this|configure|environment|confirm|proceed)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PtyPrompt:
    """One parsed interactive prompt waiting on a cloud CLI PTY."""

    kind: str  # "yes_no" | "menu" | "enter"
    prompt_text: str
    options: tuple[tuple[str, str], ...]  # (label, keystroke_sequence)
    selected_index: int = 0
    decline_keys: str = "\x03"
    fingerprint: str = ""


def _session_id(handle: Any) -> str:
    session = getattr(handle, "session", None)
    return str(getattr(session, "session_id", "") or "")


def _normalize_lines(cleaned: str) -> list[str]:
    """Return non-empty non-border lines from stripped PTY output."""
    out: list[str] = []
    for raw in cleaned.splitlines():
        line = raw.strip()
        if not line:
            continue
        stripped = line.strip("│┃|").strip()
        if not stripped or _BOX_BORDER_RE.match(stripped):
            continue
        out.append(stripped)
    return out


def _menu_keystrokes(selected_index: int, target_index: int) -> str:
    delta = target_index - selected_index
    if delta > 0:
        return ("\x1b[B" * delta) + "\r"
    if delta < 0:
        return ("\x1b[A" * (-delta)) + "\r"
    return "\r"


def _collect_menu_options(
    tail: list[str],
) -> tuple[list[tuple[bool, int | None, str]], int]:
    """Collect contiguous option rows working backwards from the bottom of ``tail``."""
    raw_opts: list[tuple[bool, int | None, str]] = []
    idx = len(tail) - 1
    while idx >= 0 and len(raw_opts) < 6:
        m = _MENU_OPTION_RE.match(tail[idx])
        if not m:
            break
        has_cursor = bool(m.group("cursor"))
        num_s = m.group("num")
        label = m.group("label").strip()
        if not label or (not has_cursor and num_s is None):
            break
        raw_opts.append((has_cursor, int(num_s) if num_s is not None else None, label))
        idx -= 1
    raw_opts.reverse()
    return raw_opts, idx


def _menu_has_valid_markers(
    raw_opts: list[tuple[bool, int | None, str]], footer_hints: bool
) -> bool:
    if any(cur for cur, _, _ in raw_opts):
        return True
    nums = [num for _, num, _ in raw_opts]
    sequential = all(n is not None for n in nums) and nums == list(range(1, len(nums) + 1))
    return sequential and footer_hints


def _parse_menu_lines(lines: list[str]) -> PtyPrompt | None:
    """Parse an Ink / TUI numbered or cursor-marked option menu at the tail."""
    tail = lines[-14:]
    footer_hints = False
    while tail and re.search(
        r"(?:enter to confirm|esc to cancel|arrow keys|↑/↓|to navigate|to select)",
        tail[-1],
        re.IGNORECASE,
    ):
        footer_hints = True
        tail.pop()

    raw_opts, header_end = _collect_menu_options(tail)
    if len(raw_opts) < 2 or not _menu_has_valid_markers(raw_opts, footer_hints):
        return None

    selected_idx = next((i for i, (cur, _, _) in enumerate(raw_opts) if cur), 0)
    header = "\n".join(ln for ln in tail[: header_end + 1] if ln)[-500:].strip()
    if not header and not footer_hints and not _INTERACTIVE_HINT_RE.search(" ".join(lines[-8:])):
        return None

    options = tuple(
        (label, _menu_keystrokes(selected_idx, i)) for i, (_, _, label) in enumerate(raw_opts)
    )
    prompt_text = header or "Confirm startup option"
    decline_keys = next((keys for label, keys in options if _NO_PREFIX_RE.match(label)), "\x1b")
    fp = f"menu:{prompt_text}|{'|'.join(lbl for lbl, _ in options)}"
    return PtyPrompt(
        kind="menu",
        prompt_text=prompt_text,
        options=options,
        selected_index=selected_idx,
        decline_keys=decline_keys,
        fingerprint=fp,
    )


def parse_pty_prompt(cleaned_output: str) -> PtyPrompt | None:
    """Detect an interactive startup prompt in ANSI-stripped PTY output."""
    lines = _normalize_lines(cleaned_output)
    if not lines:
        return None

    last = lines[-1]
    if _YN_PROMPT_RE.search(last):
        context = "\n".join(lines[-4:]).strip()
        return PtyPrompt(
            kind="yes_no",
            prompt_text=context,
            options=(("Yes", "y\r"), ("No", "n\r")),
            decline_keys="n\r",
            fingerprint=f"yn:{context}",
        )

    if _ENTER_PROMPT_RE.search(last):
        context = "\n".join(lines[-4:]).strip()
        return PtyPrompt(
            kind="enter",
            prompt_text=context,
            options=(("Continue", "\r"), ("Cancel", "\x03")),
            decline_keys="\x03",
            fingerprint=f"enter:{context}",
        )

    return _parse_menu_lines(lines)


def _is_binary_yes_no_menu(prompt: PtyPrompt) -> tuple[str, str] | None:
    """If a 2-option menu is a clear Yes/No confirmation, return ``(yes_keys, no_keys)``."""
    if len(prompt.options) != 2:
        return None
    (lbl0, keys0), (lbl1, keys1) = prompt.options
    if _YES_PREFIX_RE.match(lbl0) and _NO_PREFIX_RE.match(lbl1):
        return keys0, keys1
    if _YES_PREFIX_RE.match(lbl1) and _NO_PREFIX_RE.match(lbl0):
        return keys1, keys0
    return None


async def _race_with_cancel(
    primary: asyncio.Task[Any],
    *,
    cancel_event: asyncio.Event | None,
    turn_cancel: asyncio.Event | None,
    on_abort: Any = None,
) -> tuple[bool, bool]:
    """Race ``primary`` against external and turn cancel events.

    Returns ``(primary_completed, settled_externally)``.
    """
    waiters: set[asyncio.Task[Any]] = {primary}
    ext_task = asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
    turn_task = asyncio.create_task(turn_cancel.wait()) if turn_cancel is not None else None
    if ext_task is not None:
        waiters.add(ext_task)
    if turn_task is not None:
        waiters.add(turn_task)

    try:
        done, pending = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if primary not in done:
            if callable(on_abort):
                on_abort()
            await asyncio.gather(*pending, return_exceptions=True)
            return False, (ext_task is not None and ext_task in done)
        await asyncio.gather(*pending, return_exceptions=True)
        return True, False
    except asyncio.CancelledError:
        if callable(on_abort):
            on_abort()
        for task in waiters:
            if not task.done():
                task.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
        raise


def _early_cancel_state(
    cancel_event: asyncio.Event | None, turn_cancel: asyncio.Event | None
) -> tuple[bool, bool]:
    if cancel_event is not None and cancel_event.is_set():
        return True, True
    if turn_cancel is not None and turn_cancel.is_set():
        return True, False
    return False, False


async def ask_cloud_approval(
    handle: Any,
    call_id: str,
    name: str,
    args: dict[str, Any],
    summary: str,
    *,
    cancel_event: asyncio.Event | None = None,
) -> tuple[str, str, bool]:
    """Show a native Dodaios approval card and race it against external cancellation.

    Returns ``(decision, deny_feedback, settled_externally)``.
    """
    requester = getattr(handle, "request_approval", None)
    if not callable(requester):
        return "deny", "No approval surface is available for this session.", False

    turn_cancel: asyncio.Event | None = getattr(handle, "cancel", None)
    aborted, externally = _early_cancel_state(cancel_event, turn_cancel)
    if aborted:
        return "cancel", "", externally

    approval_task: asyncio.Task[str] = asyncio.create_task(requester(call_id, name, args, summary))
    completed, externally = await _race_with_cancel(
        approval_task, cancel_event=cancel_event, turn_cancel=turn_cancel
    )
    if not completed:
        return "cancel", "", externally
    decision = str(approval_task.result() or "deny")

    feedback = ""
    if decision == "deny":
        svc = getattr(handle, "control_service", None)
        take = getattr(svc, "take_deny_feedback", None)
        sid = _session_id(handle)
        if callable(take) and sid:
            feedback = str(take(sid, call_id) or "")
    return decision, feedback, False


async def _start_question_wait(
    svc: Any, sid: str, specs: tuple[QuestionSpec, ...], asker: str
) -> tuple[str, asyncio.Task[list[QuestionAnswer] | None] | None]:
    open_fn = getattr(svc, "open_questions", None)
    wait_fn = getattr(svc, "wait_questions", None)
    ask_fn = getattr(svc, "ask_questions", None)
    if callable(open_fn) and callable(wait_fn):
        try:
            qid = await open_fn(sid, specs, asker=asker, timeout_s=None, rationed=False)
        except RuntimeError as exc:
            log.info("cloud question card could not open: %s", exc)
            return "", None
        return qid, asyncio.create_task(wait_fn(sid, qid))
    if callable(ask_fn):
        return "", asyncio.create_task(
            ask_fn(sid, specs, asker=asker, timeout_s=None, rationed=False)
        )
    return "", None


async def ask_cloud_questions(
    handle: Any,
    specs: tuple[QuestionSpec, ...],
    *,
    asker: str = "",
    cancel_event: asyncio.Event | None = None,
) -> tuple[list[QuestionAnswer] | None, bool]:
    """Show a native Dodaios question card and race it against external cancellation.

    Returns ``(answers_or_none, settled_externally)``.
    """
    svc = getattr(handle, "control_service", None)
    sid = _session_id(handle)
    if svc is None or not sid:
        return None, False

    turn_cancel: asyncio.Event | None = getattr(handle, "cancel", None)
    aborted, externally = _early_cancel_state(cancel_event, turn_cancel)
    if aborted:
        return None, externally

    question_id, wait_task = await _start_question_wait(svc, sid, specs, asker)
    if wait_task is None:
        return None, False

    cancel_fn = getattr(svc, "cancel_question", None)

    def _abort_card() -> None:
        if question_id and callable(cancel_fn):
            cancel_fn(sid, question_id)

    completed, externally = await _race_with_cancel(
        wait_task, cancel_event=cancel_event, turn_cancel=turn_cancel, on_abort=_abort_card
    )
    if not completed:
        return None, externally
    try:
        return wait_task.result(), False
    except RuntimeError as exc:
        log.info("cloud question wait ended: %s", exc)
        return None, False


def format_question_answer_text(answer: QuestionAnswer) -> str:
    """Format one ``QuestionAnswer`` into the string shape coding CLIs expect."""
    base = as_line(answer.answer) or "No preference; decide yourself."
    if answer.source in DEFAULTED:
        suffix = (
            " (the person did not answer; your default)"
            if answer.answer
            else " (the person did not answer)"
        )
        base += suffix
    if answer.source == DELEGATOR:
        base += f" ({DELEGATOR_NOTE})"
    return base


async def leave_cloud_plan_mode(handle: Any, runner: str) -> str:
    """Transition a cloud coding thread from Plan mode to its build permission mode."""
    from dataclasses import replace

    from dodaios.agent_chat.surface_kits import kit_for
    from dodaios.core.tool_read_only import set_chat_read_only

    session = getattr(handle, "session", None)
    if session is None:
        return ""
    surface = str(getattr(session, "surface", "agent") or "agent")
    if not kit_for(surface).turn_prompts:
        return ""
    svc = getattr(handle, "control_service", None)
    store = getattr(svc, "store", None)
    read = getattr(store, "get_session", None)
    sid = str(getattr(session, "session_id", "") or "")
    now = (read(sid) if callable(read) and sid else None) or session
    build = mode_after_plan(
        ladder_key(surface, runner),
        str(getattr(now, "permission_mode", "") or ""),
        str(getattr(now, "build_mode", "") or ""),
    )
    if store is not None and sid and build != getattr(now, "permission_mode", ""):
        updated = await asyncio.to_thread(store.update_session, sid, permission_mode=build)
        now = updated or now
        await handle.emit(make_event("session_updated", {"permission_mode": build}))
    if getattr(now, "permission_mode", "") != build:
        try:
            now = replace(now, permission_mode=build)
        except TypeError:
            log.debug("cloud plan exit: test session double keeps start mode")
    handle.session = now
    if sid:
        set_chat_read_only(sid, build in PLAN_MODES)
    return build


async def answer_pty_prompt(
    handle: Any,
    prompt: PtyPrompt,
    *,
    provider_label: str,
) -> tuple[str | None, bool]:
    """Display one PTY startup prompt in Dodaios UI and return ``(keys, declined)``."""
    binary = (
        ("y\r", "n\r")
        if prompt.kind == "yes_no"
        else ("\r", "\x03")
        if prompt.kind == "enter"
        else _is_binary_yes_no_menu(prompt)
    )
    if binary is not None:
        yes_keys, no_keys = binary
        call_id = f"cloud-pty-{uuid.uuid4().hex[:10]}"
        first_line = prompt.prompt_text.splitlines()[0] if prompt.prompt_text else ""
        summary = f"{provider_label}: {first_line or 'Confirm cloud startup'}"
        decision, _, _ = await ask_cloud_approval(
            handle,
            call_id,
            "CloudStartupPrompt",
            {
                "provider": provider_label,
                "detail": prompt.prompt_text,
                "allow_always": False,
            },
            summary,
        )
        if decision in ("allow", "allow_always"):
            return yes_keys, False
        return no_keys, True

    # Multi-option menu (e.g. cloud environment selection or startup options).
    shown = prompt.options[:4]
    if len(shown) < 2:
        return None, True
    ordered = list(shown)
    if 0 < prompt.selected_index < len(ordered):
        # QuestionSpec marks index 0 as recommended; keep menu option order intact
        # and leave recommended_count=0 unless index 0 was pre-selected.
        rec_count = 0
    else:
        rec_count = 1
    spec = QuestionSpec(
        question=prompt.prompt_text[:500] or f"{provider_label}: Choose an option",
        options=tuple(QuestionOption(label=lbl[:80]) for lbl, _ in ordered),
        recommended_count=rec_count,
    )
    answers, _ = await ask_cloud_questions(handle, (spec,), asker=provider_label)
    if not answers or any(a.source == CANCELLED for a in answers):
        return prompt.decline_keys, True
    ans = answers[0]
    if ans.option_index is not None and 0 <= ans.option_index < len(shown):
        chosen_label, keys = shown[ans.option_index]
        return keys, bool(_NO_PREFIX_RE.match(chosen_label))
    typed = as_line(ans.answer).strip()
    if typed:
        return f"{typed}\r", False
    return prompt.decline_keys, True


async def confirm_cloud_environment_provision(
    handle: Any,
    *,
    provider_label: str,
    repo: str,
    branch: str = "",
    detail: str = "",
) -> str:
    """Ask the person to confirm creating a new cloud environment for ``repo``.

    Returns ``"allow"``, ``"deny"``, ``"cancel"``, or ``"no_surface"`` when the
    handle has no interactive approval callback (e.g. headless test double).
    """
    if not callable(getattr(handle, "request_approval", None)):
        return "no_surface"
    call_id = f"cloud-env-{uuid.uuid4().hex[:10]}"
    info_lines = [f"Repository: {repo}"]
    if branch:
        info_lines.append(f"Branch: {branch}")
    if detail:
        info_lines.append(detail)
    summary = (
        f"Create and configure a new {provider_label} environment for {repo} "
        "before starting this session?"
    )
    decision, _, _ = await ask_cloud_approval(
        handle,
        call_id,
        "CloudEnvironmentSetup",
        {
            "provider": provider_label,
            "repository": repo,
            "branch": branch,
            "detail": "\n".join(info_lines),
            "allow_always": False,
        },
        summary,
    )
    if decision in ("allow", "allow_always"):
        return "allow"
    return decision


def _resolve_environment_answer(
    ans: QuestionAnswer,
    choices: list[dict[str, str]],
    all_envs: tuple[dict[str, str], ...],
    create_index: int | None,
) -> tuple[str, str, bool, bool]:
    if ans.option_index is not None:
        if create_index is not None and ans.option_index == create_index:
            return "", "", True, False
        if 0 <= ans.option_index < len(choices):
            picked = choices[ans.option_index]
            return picked["id"], picked.get("label") or picked["id"], False, False
    typed = as_line(ans.answer).strip()
    if not typed:
        return "", "", False, True
    for entry in all_envs:
        if typed in (entry.get("id"), entry.get("label")):
            return entry["id"], entry.get("label") or entry["id"], False, False
    return typed, typed, False, False


async def choose_cloud_environment(
    handle: Any,
    *,
    provider_label: str,
    repo: str,
    environments: tuple[dict[str, str], ...],
    allow_create: bool = False,
) -> tuple[str, str, bool, bool]:
    """Let the person pick a cloud environment in Dodaios UI when ambiguous.

    Returns ``(env_id, label, wants_create, cancelled)``.
    """
    if not environments:
        return "", "", False, False
    max_existing = 3 if (allow_create and repo) else 4
    choices = list(environments[:max_existing])
    options = [
        QuestionOption(
            label=(e.get("label") or e.get("id") or "Environment")[:80],
            description=(e.get("detail") or e.get("id") or "")[:240],
        )
        for e in choices
    ]
    create_index: int | None = None
    if allow_create and repo:
        create_index = len(options)
        options.append(
            QuestionOption(
                label=f"Create new environment for {repo}"[:80],
                description=f"Provision a new {provider_label} environment linked to {repo}.",
            )
        )
    if len(options) < 2:
        first = choices[0]
        return first["id"], first.get("label") or first["id"], False, False

    question = (
        f"Choose which {provider_label} environment to use for {repo}:"
        if repo
        else f"Choose which {provider_label} environment to use:"
    )
    spec = QuestionSpec(question=question[:500], options=tuple(options), recommended_count=1)
    answers, _ = await ask_cloud_questions(handle, (spec,), asker=provider_label)
    if not answers:
        return "", "", False, False
    if any(a.source == CANCELLED for a in answers):
        return "", "", False, True
    return _resolve_environment_answer(answers[0], choices, environments, create_index)


def _coerce_schema_value(raw: str, schema: dict[str, Any]) -> Any:
    kind = str(schema.get("type") or "string").lower()
    if kind == "boolean":
        return raw.strip().lower() in ("true", "yes", "1", "y", "on")
    if kind == "integer":
        try:
            return int(raw.strip())
        except ValueError as exc:
            log.debug("cloud elicitation integer coercion fell back to str for %r: %s", raw, exc)
            return raw
    if kind == "number":
        try:
            return float(raw.strip())
        except ValueError as exc:
            log.debug("cloud elicitation float coercion fell back to str for %r: %s", raw, exc)
            return raw
    return raw


def _schema_to_question_specs(
    message: str, requested_schema: dict[str, Any]
) -> tuple[list[tuple[str, dict[str, Any]]], tuple[QuestionSpec, ...]] | None:
    """Convert a flat JSON-schema elicitation object into a bounded series of questions."""
    props = requested_schema.get("properties")
    if not isinstance(props, dict) or not props or len(props) > MAX_QUESTIONS:
        return None
    fields: list[tuple[str, dict[str, Any]]] = []
    specs: list[QuestionSpec] = []
    for key, raw_prop in props.items():
        if not isinstance(raw_prop, dict):
            return None
        ptype = str(raw_prop.get("type") or "string").lower()
        if ptype not in ("string", "boolean", "integer", "number"):
            return None
        title = str(raw_prop.get("title") or key).strip()
        desc = str(raw_prop.get("description") or "").strip()
        q_text = f"{message}\n{title}" if len(props) == 1 and message else title
        if desc and desc != title:
            q_text = f"{q_text}: {desc}"
        enum_vals = raw_prop.get("enum")
        if isinstance(enum_vals, list) and 2 <= len(enum_vals) <= 4:
            opts: tuple[QuestionOption, ...] = tuple(
                QuestionOption(label=str(v)[:80]) for v in enum_vals
            )
            kind = SINGLE
            rec_count = 1
        elif ptype == "boolean":
            opts = (QuestionOption(label="Yes"), QuestionOption(label="No"))
            kind = SINGLE
            rec_count = 1
        else:
            default_val = raw_prop.get("default")
            opts = (QuestionOption(label=str(default_val)[:80]),) if default_val is not None else ()
            kind = TEXT
            rec_count = 1 if opts else 0
        fields.append((str(key), raw_prop))
        specs.append(
            QuestionSpec(
                question=q_text[:500],
                options=opts,
                kind=kind,
                recommended_count=rec_count,
            )
        )
    return fields, tuple(specs)


async def _answer_form_elicitation(
    handle: Any,
    fields: list[tuple[str, dict[str, Any]]],
    specs: tuple[QuestionSpec, ...],
    *,
    asker: str,
    cancel_event: asyncio.Event | None,
) -> tuple[dict[str, Any] | None, bool]:
    answers, externally = await ask_cloud_questions(
        handle, specs, asker=asker, cancel_event=cancel_event
    )
    if externally:
        return None, True
    if not answers or any(a.source == CANCELLED for a in answers):
        return {"action": "cancel"}, False
    content: dict[str, Any] = {}
    for (key, prop), ans in zip(fields, answers, strict=True):
        raw_val = as_line(ans.answer).strip()
        if raw_val and raw_val.lower() != "skip":
            content[key] = _coerce_schema_value(raw_val, prop)
    return {"action": "accept", "content": content}, False


async def answer_elicitation_prompt(
    handle: Any,
    *,
    request_id: str,
    server_name: str,
    message: str,
    mode: str = "",
    url: str = "",
    requested_schema: dict[str, Any] | None = None,
    cancel_event: asyncio.Event | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Answer an MCP elicitation via Dodaios approval/question cards.

    Returns ``(elicitation_result_or_none, settled_externally)`` where the
    result uses the standard MCP shape ``{"action": "accept"|"decline"|"cancel", ...}``.
    """
    prompt_msg = (message or "").strip() or f"{server_name or 'MCP server'} requests confirmation."
    schema = requested_schema if isinstance(requested_schema, dict) else {}
    form_mapped = None if (mode == "url" or url) else _schema_to_question_specs(prompt_msg, schema)
    if form_mapped is not None:
        fields, specs = form_mapped
        return await _answer_form_elicitation(
            handle, fields, specs, asker=server_name or "Cloud", cancel_event=cancel_event
        )

    call_id = f"cloud-elicit-{request_id or uuid.uuid4().hex[:8]}"
    args: dict[str, Any] = {"server": server_name, "allow_always": False}
    args["url" if url else "detail"] = url or prompt_msg
    summary = f"{server_name}: {prompt_msg}" if server_name else prompt_msg
    decision, _, externally = await ask_cloud_approval(
        handle, call_id, "CloudElicitation", args, summary, cancel_event=cancel_event
    )
    if externally:
        return None, True
    if decision in ("allow", "allow_always"):
        return {"action": "accept", "content": {}}, False
    return {"action": "cancel" if decision == "cancel" else "decline"}, False


def _parse_dialog_options(raw_opts: Any) -> list[tuple[str, str, Any]]:
    if not isinstance(raw_opts, list) or not (2 <= len(raw_opts) <= 4):
        return []
    parsed_opts: list[tuple[str, str, Any]] = []
    for item in raw_opts:
        if isinstance(item, dict):
            lbl = str(item.get("label") or item.get("title") or item.get("value") or "").strip()
            desc = str(item.get("description") or "").strip()
            val = item.get("value", lbl)
        else:
            lbl, desc, val = str(item).strip(), "", item
        if lbl:
            parsed_opts.append((lbl, desc, val))
    return parsed_opts if len(parsed_opts) >= 2 else []


async def _answer_dialog_options(
    handle: Any,
    summary: str,
    parsed_opts: list[tuple[str, str, Any]],
    *,
    provider_label: str,
    cancel_event: asyncio.Event | None,
) -> tuple[dict[str, Any] | None, bool]:
    spec = QuestionSpec(
        question=summary[:500],
        options=tuple(
            QuestionOption(label=lbl[:80], description=desc[:240]) for lbl, desc, _ in parsed_opts
        ),
        recommended_count=1,
    )
    answers, externally = await ask_cloud_questions(
        handle, (spec,), asker=provider_label, cancel_event=cancel_event
    )
    if externally:
        return None, True
    if not answers or any(a.source == CANCELLED for a in answers):
        return {"status": "cancelled", "result": {}}, False
    ans = answers[0]
    if ans.option_index is not None and 0 <= ans.option_index < len(parsed_opts):
        lbl, _, val = parsed_opts[ans.option_index]
        return {
            "status": "completed",
            "result": {"selected": lbl, "value": val, "index": ans.option_index},
        }, False
    return {"status": "completed", "result": {"text": as_line(ans.answer)}}, False


async def answer_user_dialog_prompt(
    handle: Any,
    *,
    request_id: str,
    dialog: dict[str, Any],
    provider_label: str = "Claude Cloud",
    cancel_event: asyncio.Event | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Answer a ``request_user_dialog`` prompt via Dodaios approval/question cards.

    Returns ``(dialog_response_or_none, settled_externally)`` with
    ``{"status": "completed"|"cancelled", "result": {...}}``.
    """
    title = str(
        dialog.get("title") or dialog.get("dialog_kind") or dialog.get("kind") or ""
    ).strip()
    body = str(dialog.get("message") or dialog.get("description") or "").strip()
    summary = (
        f"{title}: {body}" if title and body else (title or body or f"{provider_label} dialog")
    )
    parsed_opts = _parse_dialog_options(dialog.get("options") or dialog.get("choices"))
    if parsed_opts:
        return await _answer_dialog_options(
            handle, summary, parsed_opts, provider_label=provider_label, cancel_event=cancel_event
        )

    call_id = f"cloud-dialog-{request_id or uuid.uuid4().hex[:8]}"
    decision, feedback, externally = await ask_cloud_approval(
        handle,
        call_id,
        "CloudDialog",
        {"provider": provider_label, "detail": body or title, "allow_always": False},
        summary,
        cancel_event=cancel_event,
    )
    if externally:
        return None, True
    if decision in ("allow", "allow_always"):
        return {"status": "completed", "result": {"confirmed": True, "approved": True}}, False
    return {
        "status": "cancelled",
        "result": {"confirmed": False, **({"reason": feedback} if feedback else {})},
    }, False
