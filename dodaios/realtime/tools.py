"""Provider-neutral realtime tool declarations and safe execution bridge."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID, uuid4

from dodaios.brain.cu_gate import (
    CU_BLOCKED_MODEL_FEEDBACK,
    CU_VEHICLE_TOOL_NAMES,
    llm_computer_use_allowed,
)
from dodaios.brain.spawn_gate import (
    is_spawn_decline_or_feature_talk,
    is_spawn_vehicle_call,
    llm_spawn_allowed,
    names_spawn_vehicle,
    spawn_blocked_feedback,
)
from dodaios.brain.tool_use_loop import (
    _is_instructional_question,
    _is_meta_debug_intent,
    _is_self_identification,
    _is_side_effect_tool,
    _is_stt_hallucinated,
    _should_block_action_as_research,
)
from dodaios.brain.turn_planner import (
    is_action_order,
    is_assistant_tasking,
    plan_turn,
)
from dodaios.core import runtime_refs
from dodaios.core.agent_orchestration import (
    is_agent_orchestration_tool,
    is_coding_agent_inspection,
)
from dodaios.core.protocols import (
    RiskTier,
    SupervisorToolDescriptor,
    SupervisorToolGateway,
    SupervisorToolRequest,
)
from dodaios.core.tool_images import (
    MCP_MAX_IMAGES,
    extract_artifact_images,
    strip_output_image,
)
from dodaios.safety.command_impact import READ
from dodaios.safety.tool_executor import VOICE_CONFIRM_SENTINEL
from dodaios.voice.echo_confirmation import classify_response
from dodaios.voice.tool_confirmation import format_tool_confirmation

_VALID_WIRE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_MAX_DESCRIPTION_CHARS = 4_000
_MAX_ARGUMENT_CHARS = 32_000
# Maintainer mandate 2026-08-24: context caps are not a cost lever. The old
# 8 000-char cut hid tool data the model had to speak one turn later. The
# remaining bound only keeps a single result inside the 128k live window.
_MAX_RESULT_CHARS = 100_000
# ADR-0035 §4 compact rendering for the live model: router-brain tool
# descriptions run to 500-2 900 characters of usage prose written for a
# text model with a 12-round loop; the live model needs the purpose and the
# parameters, and the ToolExecutor enforces the risk rules regardless. A
# sentence boundary is preferred when cutting.
COMPACT_DESCRIPTION_CHARS = 4_000
COMPACT_PARAMETER_DESCRIPTION_CHARS = 4_000
#: Rough token estimate for the declaration budget (characters per token).
CHARS_PER_TOKEN = 4
# Drop order when a declaration set exceeds its budget (ADR-0035 §4): the
# lowest-priority family goes first, longest declaration first inside it.
# Dropped tools stay reachable through ``jarvis_action``. Families are
# matched on the tool name; anything unmatched is the last to go.
#
# Order (live lesson 2026-08-19 12:50, the first hybrid session): one freshly
# installed MCP plugin contributed ~80 namespaced tools and the budget then
# dropped the ENTIRE coding-workspace family (agentic-ide-*) while dozens of
# that plugin's tools stayed declared. Namespaced plugin/MCP tools go first —
# they are the most numerous, the most domain-specific, and each is gated at
# execute time on the user naming its service anyway — then connected CLIs,
# then the coding workspace, then everything else.
_BUDGET_DROP_FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("mcp", re.compile(r"^mcp__|/")),
    ("cli", re.compile(r"^cli_")),
    ("agentic-ide", re.compile(r"^agentic[-_]ide[-_]")),
)

log = logging.getLogger(__name__)


def _wire_name(name: str) -> str:
    """Return a deterministic identifier accepted by both provider families."""
    if _VALID_WIRE_NAME.fullmatch(name):
        return name
    normalized = re.sub(r"[^A-Za-z0-9_]", "_", name).strip("_") or "tool"
    if not normalized[0].isalpha() and normalized[0] != "_":
        normalized = f"tool_{normalized}"
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:10]
    return f"{normalized[:52]}_{digest}"


def _plain_wire_alias(name: str) -> str:
    """Hyphen-to-underscore form without the uniqueness hash.

    Vertex Live declares hyphenated catalog names as ``run_skill_<digest>``
    because ``run-skill`` is not a legal identifier. Models routinely drop
    the digest and call ``run_skill``. Live 2026-08-20: that miss surfaced as
    "unknown realtime tool" and the user heard that the skill could not load.
    """
    alias = re.sub(r"[^A-Za-z0-9_]", "_", str(name or "")).strip("_")
    if not alias or not _VALID_WIRE_NAME.fullmatch(alias):
        return ""
    return alias


def canonical_tool_wire_name(name: str) -> str:
    """Strip a Gemini/Vertex tool-set prefix from a function-call name.

    Vertex Live groups ``function_declarations`` under an unnamed Tool and
    reports calls as ``{toolset}:{function}`` (live 2026-08-19 16:07:
    ``default:run_shell``). AI Studio and OpenAI send the bare declared
    name. Only an identifier prefix plus a legal wire-name suffix is
    stripped — URLs and other colons stay intact. The original name is
    still what ``send_tool_result`` must echo back on the wire.
    """
    raw = str(name or "").strip()
    if not raw or ":" not in raw:
        return raw
    prefix, suffix = raw.split(":", 1)
    if suffix and prefix.isidentifier() and _VALID_WIRE_NAME.fullmatch(suffix):
        return suffix
    return raw


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


#: Spoken-outcome contract for a tool that acted but could not check the
#: effect (``output["verified"] is False``). The system prompt already forbids
#: claiming an outcome no successful result supports; this makes the result
#: itself say "attempt, not outcome", in the field the model reads for
#: confirmation questions too. Live 2026-08-26 19:50: a blind media-key
#: "play" came back ``ok: true`` and the voice said "I've just started some
#: cool music on YouTube Music" while nothing played.
_UNVERIFIED_OUTCOME_INSTRUCTION = (
    "This result is an ATTEMPT, not a confirmed outcome: the tool acted but "
    "could not verify that anything changed. Tell the user in one short "
    "sentence what was tried and that you cannot confirm it from here; never "
    "say it is done, playing, running, or started. Offer the next step in the "
    "same breath instead of asking them to wait."
)


def _outcome_unverified(output: Any) -> bool:
    """Whether a tool explicitly marked its own outcome as unchecked."""
    return isinstance(output, dict) and output.get("verified") is False


def _bounded_result(
    success: bool,
    output: Any,
    error: str | None,
    artifacts: Any = None,
) -> dict[str, Any]:
    clean_output, out_image = strip_output_image(output)
    images: list[dict[str, str]] = []
    if out_image is not None:
        images.append({"mime": out_image[0], "data": out_image[1]})
    if success and artifacts:
        _, art_images = extract_artifact_images(
            artifacts, max_images=max(0, MCP_MAX_IMAGES - len(images))
        )
        for mime, data in art_images:
            images.append({"mime": mime, "data": data})
    payload: dict[str, Any] = {
        "success": bool(success),
        "output": _json_safe(clean_output),
        "error": str(error) if error else None,
    }
    unverified = success and _outcome_unverified(clean_output)
    if unverified:
        payload["unverified"] = True
        payload["instruction"] = _UNVERIFIED_OUTCOME_INSTRUCTION
    serialized = json.dumps(payload, ensure_ascii=False, default=str)
    if len(serialized) <= _MAX_RESULT_CHARS:
        if images:
            payload["_images"] = images
        return payload
    truncated: dict[str, Any] = {
        "success": bool(success),
        "output": serialized[:_MAX_RESULT_CHARS],
        "error": (
            f"Tool output was truncated from {len(serialized)} characters "
            f"to {_MAX_RESULT_CHARS}."
        ),
        "truncated": True,
    }
    if unverified:
        truncated["unverified"] = True
        truncated["instruction"] = _UNVERIFIED_OUTCOME_INSTRUCTION
    if images:
        truncated["_images"] = images
    return truncated


def _compact_text(text: str, limit: int) -> str:
    """Cut ``text`` to ``limit`` characters, preferring a sentence boundary."""
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    cut = value[:limit]
    boundary = max(cut.rfind(". "), cut.rfind(".\n"), cut.rfind("! "), cut.rfind("? "))
    if boundary >= limit // 2:
        return cut[: boundary + 1].strip()
    return cut.rstrip() + "…"


def _compact_schema(schema: Any, parameter_description_limit: int) -> Any:
    """Return ``schema`` with every nested ``description`` capped; structure intact."""
    if isinstance(schema, dict):
        compacted: dict[str, Any] = {}
        for key, value in schema.items():
            if key == "description" and isinstance(value, str):
                compacted[key] = _compact_text(value, parameter_description_limit)
            else:
                compacted[key] = _compact_schema(value, parameter_description_limit)
        return compacted
    if isinstance(schema, list):
        return [_compact_schema(item, parameter_description_limit) for item in schema]
    return schema


def _plugin_id_of(name: str) -> str:
    """``"<plugin>/<tool>"`` → ``"<plugin>"``; ``""`` for native tools."""
    pid, sep, _rest = str(name or "").partition("/")
    return pid if sep else ""


_CALL_RISK_TIERS = frozenset({"safe", "monitor", "ask", "block"})
_SUPPORTED_CONFIRM_LOCALES: tuple[str, ...] = ("de", "en", "es", "pt")
_MAX_MIDFLIGHT_WORDS = 6
_GREETING_OR_FAREWELL_RE = re.compile(
    r"^(?:hallo|hi|hey|servus|moin|guten\s+(?:morgen|tag|abend)|"  # i18n-allow: voice guard
    r"tsch[üu]ss|ciao|auf\s+wiedersehen|"  # i18n-allow: voice guard
    r"hello|good\s+(?:morning|afternoon|evening)|"
    r"bye|goodbye|hola|adi[óo]s|ol[áa]|adeus)[!?.…,\s]*$",
    re.IGNORECASE,
)
_LEADING_CANCELLATION_RE = re.compile(
    r"^(?:nein|no|nicht|abbrechen|abbruch|stopp?|cancel|abort|"  # i18n-allow: voice guard
    r"never\s*mind|don'?t|do\s+not|doch\s+nicht|"  # i18n-allow: voice guard
    r"lass\s+(?:das|es)"  # i18n-allow: voice guard
    r"(?:\s+(?:sein|bleiben|lieber|einfach|gut\s+sein|bitte))?(?:\s*[.!?,;]|$)|"  # i18n-allow
    r"vergiss\s+es|forget\s+it|h[öo]r\s+auf|aufh[öo]ren|"  # i18n-allow: voice guard
    r"cancela(?:r)?|d[ée]jalo|n[ãa]o|deixa\s+estar)\b",
    re.IGNORECASE,
)
_GERMAN_CAUSATIVE_LASS_RE = re.compile(
    r"^\s*lass(?:e|t)?\b",  # i18n-allow: voice guard
    re.IGNORECASE,
)
_EXTRA_CANCEL_PHRASES_RE = re.compile(
    r"\b(?:don'?t|do\s+not|forget\s+it|never\s*mind|vergiss\s+es|"
    r"h[öo]r\s+auf|aufh[öo]ren|kein(?:e[nmrs]?)?)\b",  # i18n-allow: voice guard
    re.IGNORECASE,
)
_AGENT_TARGET_RE = re.compile(
    r"\b(?:agents?|agenten|panes?|threads?)\b",  # i18n-allow: voice guard
    re.IGNORECASE,
)


def _classify_across_locales(text: str, *, language: str = "") -> tuple[str, ...]:
    lang = str(language or "").strip().lower().split("-", 1)[0]
    # Spanish's veto list includes bare ``mal`` ("bad"), which collides with the
    # everyday German modal particle ("Starte mal einen Neon Agent."). Only
    # check the active session locale plus English when a locale is known, and
    # skip Spanish when an unlabelled short utterance carries German ``mal``.
    locales: tuple[str, ...]
    if lang:
        locales = (lang, "en")
    elif re.search(r"\bmal\b", text, re.IGNORECASE):
        locales = ("de", "en", "pt")
    else:
        locales = _SUPPORTED_CONFIRM_LOCALES
    verdicts: list[str] = []
    seen: set[str] = set()
    for loc in locales:
        code = str(loc or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        try:
            verdicts.append(classify_response(text, language=code))
        except (ValueError, TypeError, RuntimeError) as exc:
            log.debug("realtime tool guard: response classifier skipped (%s): %s", code, exc)
            continue
    return tuple(verdicts)


def _is_cancellation_or_veto(text: str, *, language: str = "") -> bool:
    """True when ``text`` cancels or declines an active/proposed action."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    if _LEADING_CANCELLATION_RE.match(cleaned):
        return True
    if len(cleaned.split()) <= _MAX_MIDFLIGHT_WORDS:
        if _EXTRA_CANCEL_PHRASES_RE.search(cleaned):
            return True
        # Causative German delegation ("let an agent check/handle this") uses
        # "lass" as "let", not as a standalone abort command.
        if (
            _GERMAN_CAUSATIVE_LASS_RE.match(cleaned)
            and names_spawn_vehicle(cleaned)
            and not is_spawn_decline_or_feature_talk(cleaned)
        ):
            return False
        if "veto" in _classify_across_locales(cleaned, language=language):
            return True
    return False


_WORKSPACE_DISPATCH_ACTIONS = frozenset({
    "create",
    "open_workspace",
    "send",
    "restart",
    "fork",
})
_NAMED_AGENT_TARGET_KEYS = (
    "agent",
    "to",
    "target_agent",
    "recipient",
    "name",
    "thread",
    "workspace",
)


def _is_cancelled_workspace_create(
    name: str,
    arguments: dict[str, Any] | None,
    text: str,
    *,
    language: str = "",
) -> bool:
    """A cancellation/veto ("Nein, stopp", "Cancel that") never dispatches a workspace agent."""
    return (
        name == "workspace-orchestrate"
        and isinstance(arguments, dict)
        and arguments.get("action") in _WORKSPACE_DISPATCH_ACTIONS
        and _is_cancellation_or_veto(text, language=language)
    )


def _is_workspace_inspection_veto(
    name: str,
    arguments: dict[str, Any] | None,
    text: str,
) -> bool:
    """A pure inspection turn targeting an existing agent never creates or sends."""
    return (
        name == "workspace-orchestrate"
        and isinstance(arguments, dict)
        and arguments.get("action") in _WORKSPACE_DISPATCH_ACTIONS
        and is_coding_agent_inspection(text)
    )


def _targets_named_agent(
    name: str,
    arguments: dict[str, Any] | None,
    text: str,
) -> bool:
    """True when an agent-handoff call names a target explicitly mentioned in ``text``."""
    if not is_agent_orchestration_tool(name) or not isinstance(arguments, dict):
        return False
    lowered = text.casefold()
    for key in _NAMED_AGENT_TARGET_KEYS:
        raw = str(arguments.get(key) or "").strip()
        if len(raw) < 2 or raw.casefold() == "free":
            continue
        if re.search(rf"\b{re.escape(raw.casefold())}\b", lowered):
            return True
    return False


_EXPLICIT_THINKING_OUT_LOUD_RE = re.compile(
    r"\b(?:"
    r"(?:just|only)\s+(?:thinking\s+out\s+loud|brainstorming|musing|wondering)"
    r"|don'?t\s+(?:build|implement|code|change|do|start|spawn)\s+(?:it|this|that|anything)(?:\s+yet)?"
    r"|nur\s+laut\s+(?:nach\s*)?(?:denken|nachdenken|gedacht)"  # i18n-allow: voice guard
    r"|denke\s+nur\s+laut\s+nach"  # i18n-allow: voice guard
    r"|noch\s+nichts\s+(?:bauen|implementieren|machen|starten|spawnen)"  # i18n-allow: voice guard
    r"|erstmal\s+nur\s+(?:brainstorm\w*|nachdenken|besprechen|reden)"  # i18n-allow: voice guard
    r")\b",
    re.IGNORECASE,
)
_IMPLICIT_CODING_CHANGE_RE = re.compile(
    r"\b(?:"
    r"make\s+(?!sense\b|sure\b|up\b|it\s+through\b)[\w\s'-]{1,40}\b"
    r"(?:smaller|bigger|larger|shorter|wider|narrower|faster|slower|cleaner|simpler|"
    r"darker|lighter|brighter|smoother|equal|identical|consistent|responsive|compact|"
    r"visible|hidden|clickable|work|match)"
    r"|(?:it\s+would|would)\s+be\s+(?:cool|nice|great|awesome|helpful|better)\s+if\b"
    r"|(?:es\s+)?w[äa]re\s+(?:cool|nice|sch[öo]n|super|gut|besser|hilfreich)"  # i18n-allow
    r",?\s+wenn\b"
    r"|ich\s+(?:m[öo]chte|h[äa]tte\s+gern\w*|will),?\s+dass\b"  # i18n-allow
    r")\b",
    re.IGNORECASE,
)


def _is_coding_agent_create(name: str, arguments: dict[str, Any] | None) -> bool:
    """True when the call spawns a new coding agent via workspace-orchestrate or delegate."""
    if not isinstance(arguments, dict):
        return False
    canonical = str(name or "").strip().lower().replace("-", "_")
    if canonical == "workspace_orchestrate":
        return str(arguments.get("action") or "").strip().lower() == "create"
    if canonical == "delegate":
        target = str(arguments.get("target") or "").strip().lower().partition(":")[0]
        return target.replace("-", "_") == "coding_agent"
    return False


def _is_implicit_coding_change_request(
    arguments: dict[str, Any] | None,
    text: str,
    *,
    language: str = "",
) -> bool:
    """True for natural code/UI/bugfix wishes (incl. annotated screenshots) without 'spawn'."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    if (
        _GREETING_OR_FAREWELL_RE.fullmatch(cleaned)
        or _is_cancellation_or_veto(cleaned, language=language)
        or is_spawn_decline_or_feature_talk(cleaned)
        or _is_instructional_question(cleaned)
        or _is_self_identification(cleaned)
        or is_coding_agent_inspection(cleaned)
        or _EXPLICIT_THINKING_OUT_LOUD_RE.search(cleaned)
    ):
        return False
    if cleaned.endswith("?") and not is_assistant_tasking(cleaned):
        return False
    if _IMPLICIT_CODING_CHANGE_RE.search(cleaned):
        return True
    return _has_annotated_brief(arguments)


def _has_annotated_brief(arguments: dict[str, Any] | None) -> bool:
    if isinstance(arguments, dict):
        refs = arguments.get("image_refs")
        has_images = isinstance(refs, list) and any(str(item or "").strip() for item in refs)
        has_brief = bool(str(arguments.get("prompt") or arguments.get("task") or "").strip())
        if has_images and has_brief:
            return True
    return False


def _orders_tool_action(
    name: str,
    arguments: dict[str, Any] | None,
    text: str,
    *,
    language: str = "",
) -> bool:
    """True when ``text`` orders this tool (action verb, coding change, or agent handoff)."""
    if _is_cancelled_workspace_create(name, arguments, text, language=language):
        return False
    coding_create = _is_coding_agent_create(name, arguments)
    if coding_create and _EXPLICIT_THINKING_OUT_LOUD_RE.search(text):
        return False
    if is_action_order(text):
        return True
    if coding_create and _is_implicit_coding_change_request(arguments, text, language=language):
        return True
    return (
        is_agent_orchestration_tool(name)
        and not _is_cancellation_or_veto(text, language=language)
        and not is_spawn_decline_or_feature_talk(text)
        and (
            names_spawn_vehicle(text)
            or _targets_named_agent(name, arguments, text)
        )
    )


def is_explicit_action_order(text: str, *, language: str = "") -> bool:
    """Whether ``text`` is an uncancelled explicit order suitable to survive a brief aside."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    if _is_cancellation_or_veto(cleaned, language=language):
        return False
    if (
        _is_instructional_question(cleaned)
        or _is_self_identification(cleaned)
        or is_coding_agent_inspection(cleaned)
    ):
        return False
    explicit_agent = (
        names_spawn_vehicle(cleaned)
        and not is_spawn_decline_or_feature_talk(cleaned)
    )
    if not is_action_order(cleaned) and not explicit_agent:
        return False
    if _is_meta_debug_intent(cleaned) and not explicit_agent:
        return False
    return True


def is_brief_midflight_interjection(text: str, *, language: str = "") -> bool:
    """Whether ``text`` is a brief mid-flight aside that neither cancels nor replaces an order.

    Live voice calls (2026-12-06) routinely receive short user reactions like
    "Wieso?" while read-only lookups for an explicit order are still in flight.
    Cancellations, hesitations ("warte", "wait"), confirmations, greetings,
    new orders, agent/pane references, and world-data questions all return False.
    """
    cleaned = str(text or "").strip()
    if not cleaned or len(cleaned.split()) > _MAX_MIDFLIGHT_WORDS:
        return False
    if _GREETING_OR_FAREWELL_RE.fullmatch(cleaned) or _AGENT_TARGET_RE.search(cleaned):
        return False
    if _is_cancellation_or_veto(cleaned, language=language):
        return False
    verdicts = _classify_across_locales(cleaned, language=language)
    if any(verdict in {"veto", "ambiguous", "confirm"} for verdict in verdicts):
        return False
    if is_action_order(cleaned):
        return False
    if (
        _is_instructional_question(cleaned)
        or _is_self_identification(cleaned)
        or _is_meta_debug_intent(cleaned)
    ):
        return False
    try:
        if plan_turn(cleaned).reasons:
            return False
    except (ValueError, TypeError, RuntimeError) as exc:
        log.debug("realtime tool guard: mid-flight planner check failed: %s", exc)
        return False
    return True


def _effective_call_tier(
    descriptor: SupervisorToolDescriptor,
    arguments: dict[str, Any] | None,
) -> str:
    """Static descriptor tier, refined by ``risk_tier_for_args`` when present.

    ``youtube_music`` / ``spotify`` are statically ``monitor`` because play
    mutates. ``now_playing`` is ``safe``. Live 2026-08-19 17:46: the shape
    guard used only the static tier and refused "Welches Lied".  # i18n-allow
    """
    static = str(getattr(descriptor, "risk_tier", "monitor") or "monitor")
    if static not in _CALL_RISK_TIERS:
        static = "monitor"
    hook = getattr(descriptor, "risk_tier_for_args", None)
    if not callable(hook):
        return static
    try:
        dynamic = hook(arguments if isinstance(arguments, dict) else {})
    except Exception:  # noqa: BLE001 — a broken hook must not brick the call
        return static
    if dynamic in _CALL_RISK_TIERS:
        return str(dynamic)
    return static


def _call_only_reads(
    descriptor: SupervisorToolDescriptor,
    arguments: dict[str, Any] | None,
) -> bool:
    """True when THIS call's own arguments make it a pure read.

    Asks the tool's ``describe_args`` hook, whose ``level`` vocabulary is the
    one in :mod:`dodaios.safety.command_impact` (``read`` / ``modify`` /
    ``destructive``) — the same deterministic classification the confirmation
    question already speaks. No hook, no answer: absent evidence a call counts
    as consequential, never as a read.

    Live forensic 2026-08-20 15:35: "ob mein PC gerade überhitzt, überlastet
    ist" made the live model call ``run_shell``. The tool is statically a
    side-effect tool, so the shape gate below judged the call by the worst
    command ``run_shell`` could ever carry and refused a read of the user's own
    machine — twice in a row, and the user heard "actions don't work right
    now". A question about the user's world is exactly the turn a READ answers;
    the imperative rule exists for commands that CHANGE something.
    """
    hook = getattr(descriptor, "describe_args", None)
    if not callable(hook):
        return False
    try:
        described = hook(arguments if isinstance(arguments, dict) else {})
    except Exception:  # noqa: BLE001 — a broken hook must not brick the call
        return False
    if not isinstance(described, dict):
        return False
    return str(described.get("level", "")).strip().lower() == READ


def _is_music_plugin(name: str) -> bool:
    try:
        from dodaios.core.music_constants import MUSIC_PLUGIN_IDS
    except Exception:  # noqa: BLE001 — a missing constant must not brick the guard
        return False
    return name in MUSIC_PLUGIN_IDS


def _skill_match_index() -> Any | None:
    """The deterministic skill index, or ``None`` when unavailable.

    Delegates to the one implementation in ``dodaios.skills.skill_context``
    so this guard and the session's routing decision cannot drift apart —
    a copy of it lived here and said "mirrors" in its own docstring, which
    is the shape of a future disagreement, not a safeguard against one.
    """
    try:
        from dodaios.skills.skill_context import current_match_index

        return current_match_index()
    except Exception:  # noqa: BLE001 — planning keeps its static fallbacks
        return None


def _turn_shape_refusal(
    descriptor: SupervisorToolDescriptor,
    name: str,
    user_text: str,
    arguments: dict[str, Any] | None = None,
    *,
    language: str = "",
) -> str:
    """Refuse a native call whose tool the user's words cannot have asked for.

    The live model holds the whole catalog (ADR-0035) and, on a garbled or
    conversational turn, picks SOMETHING: in the first hybrid session
    (2026-08-19 12:50) "Was genau, wie ist mein X-Shield?" called a
    freshly installed plugin's balance tool, and "Was oh mein Gott, wieso lag
    es so rum?" called app-restart — an ``ask``-tier tool whose two-turn
    confirmation the very next utterance could have answered. Prompt
    compliance is not a correctness boundary (BUG-047 class rule); the
    boundary is here, at execute time, on the user's own words:  # i18n-allow: quoted utterances

    * a namespaced plugin/MCP tool runs only when the turn names that plugin
      (its id, its usage-card keywords, or a noun of its own tools) — the same
      relevance rule the router brain applies before it even sees them;
    * an ``ask``-tier tool runs only on a turn that ORDERS an action (an
      action verb); a question, an exclamation, or a greeting never does;
    * any other non-``safe`` tool runs only on a turn that orders, tasks, or
      asks for the user's world (a planner reason) — a turn with none of
      those ("Was geht ab?", "Okay.") gets no side effect.  # i18n-allow: quoted utterances

    Both the tier and the consequence are per-call, not per-tool:
    ``risk_tier_for_args`` can mark a read such as ``now_playing`` ``safe``
    even when the tool is statically ``monitor``, and ``describe_args`` says
    whether THIS call's arguments only read. A call that only reads skips the
    imperative rule and lands on the world-reason rule instead — a question
    about the user's machine is answered by reading it, not by refusing. A
    music *write* (play/pause/skip) still needs an order — "Welches Lied" must
    not restart the player.  # i18n-allow

    Read-only ``safe`` tools are never refused here. An empty utterance
    (non-conversational launch routes) fails open. Returns the model-facing
    refusal text, or ``""`` to allow.
    """
    text = str(user_text or "").strip()
    if not text:
        return ""
    plugin_id = _plugin_id_of(name)
    if plugin_id:
        try:
            from dodaios.marketplace.plugin_relevance import plugin_is_relevant

            relevant = plugin_is_relevant(text, plugin_id, [descriptor])
        except Exception:  # noqa: BLE001 — a relevance fault must not brick the plugin
            relevant = True
        if not relevant:
            return (
                f"{name} was not run: the user did not mention the {plugin_id} "
                "service, so its functions are not what this request asks for. "
                "Answer the user's actual request; call a plugin function only "
                "when the user names that service or clearly asks for it."
            )
    tier = _effective_call_tier(descriptor, arguments)
    if tier == "safe":
        return ""
    if _is_workspace_inspection_veto(name, arguments, text):
        return (
            "The user's latest request is to inspect an existing agent. "
            "Use workspace-orchestrate find and observe. No agent was started "
            "or assigned work by this call."
        )
    orders = _orders_tool_action(name, arguments, text, language=language)
    reads_only = _call_only_reads(descriptor, arguments)
    if not reads_only and (tier in {"ask", "block"} or _is_side_effect_tool(descriptor)):
        if orders:
            return ""
        return (
            f"{name} was not run: the user's words do not order an action — "
            "they are a question, a remark, or a greeting. Never start a "
            "consequential action from such a turn. Answer the user directly, "
            "or ask what they want done."
        )
    if orders or is_assistant_tasking(text):
        return ""
    if _is_music_plugin(name) and not reads_only:
        return (
            f"{name} was not run: the user's words do not order an action — "
            "they are a question, a remark, or a greeting. Never start a "
            "consequential action from such a turn. Answer the user directly, "
            "or ask what they want done."
        )
    try:
        # The skill index travels ONLY for ``run-skill``. Without it the
        # planner's vocabulary knows just the literal word "skill", so an
        # utterance that NAMES an installed skill scores no reason and this
        # guard refused ``run-skill`` on a turn the router had already routed
        # with ``reasons=skill`` moments earlier (live 2026-08-20,
        # "Morgenroutine"). One planner asked two ways is a coin flip.
        #
        # Scoped deliberately: an installed skill scoring FIRE says something
        # about whether a SKILL applies, and nothing about whether some
        # unrelated monitor-tier plugin call is warranted. Handing the index to
        # every tool would let "ich brauche Konzentration" — a remark, not an
        # order — buy a side effect for any tool the live model happened to
        # pick, which is the exact thing this gate exists to refuse.
        skill_index = _skill_match_index() if name == "run-skill" else None
        has_world_reason = bool(plan_turn(text, skill_index=skill_index).reasons)
    except Exception:  # noqa: BLE001 — the planner must not brick a tool call
        has_world_reason = True
    if has_world_reason:
        return ""
    return (
        f"{name} was not run: nothing in the user's words asks for it — no "
        "action, no request about their data or services. Answer the user "
        "directly; if you are unsure what they want, ask."
    )


def _declaration_size(declaration: dict[str, Any]) -> int:
    try:
        return len(json.dumps(declaration, ensure_ascii=False, default=str))
    except Exception:  # noqa: BLE001 - an unserializable schema counts as large
        return _MAX_DESCRIPTION_CHARS


def _drop_rank(name: str, keep_last: Collection[str] = ()) -> int:
    """Lower rank = dropped earlier (ADR-0035 §4 family order).

    ``keep_last`` names outrank every family — they are the LAST to go. The
    bridge fills it with the connected music connectors (``spotify`` /
    ``youtube_music``, whichever holds a credential): on this box the
    "everything else, biggest first" bucket dropped both of them under the
    8k-token wire budget (live 2026-08-22 18:16, 169 over-budget names), so
    "mach Musik an" had no native function to land on while a dozen small
    first-party tools nobody had asked for stayed declared. A connected
    connector is something the user set up on purpose; it is declared before
    anything the catalog merely happens to contain.
    """
    if name in keep_last:
        return len(_BUDGET_DROP_FAMILIES) + 1
    for rank, (_family, pattern) in enumerate(_BUDGET_DROP_FAMILIES):
        if pattern.search(name):
            return rank
    return len(_BUDGET_DROP_FAMILIES)


def _connected_music_connectors() -> tuple[str, ...]:
    """The music connector tool names holding a usable credential, or ``()``.

    Read through ``dodaios.core.music_service`` (cached for a few seconds there);
    any fault answers "none" — the budget must never depend on a keyring read
    succeeding.
    """
    try:
        from dodaios.core.music_service import connected_music_services

        return tuple(str(name) for name in connected_music_services())
    except Exception as exc:  # noqa: BLE001 — a probe fault must not brick the catalog
        log.debug("realtime tool bridge: music connector probe skipped: %s", exc)
        return ()


def _apply_declaration_budget(
    rendered: list[tuple[str, dict[str, Any]]],
    budget_chars: int,
    *,
    keep_last: Collection[str] = (),
) -> tuple[list[tuple[str, dict[str, Any]]], list[str]]:
    """Trim ``rendered`` (name, declaration) pairs to ``budget_chars``.

    Deterministic: the lowest-priority family goes first, the longest
    declaration first inside it, ties by name; ``keep_last`` names go after
    every family. Returns (kept in the original order, dropped names in drop
    order). ``budget_chars <= 0`` keeps all.
    """
    if budget_chars <= 0:
        return list(rendered), []
    sizes = {name: _declaration_size(decl) for name, decl in rendered}
    total = sum(sizes.values())
    if total <= budget_chars:
        return list(rendered), []
    keep = frozenset(keep_last)
    drop_order = sorted(
        (name for name, _decl in rendered),
        key=lambda name: (_drop_rank(name, keep), -sizes[name], name),
    )
    dropped: list[str] = []
    for name in drop_order:
        if total <= budget_chars:
            break
        dropped.append(name)
        total -= sizes[name]
    dropped_set = set(dropped)
    kept = [(name, decl) for name, decl in rendered if name not in dropped_set]
    return kept, dropped


@dataclass(slots=True)
class _PendingConfirmation:
    trace_id: UUID
    tool_name: str
    confirmed: bool = False


class RealtimeToolBridge:
    """Expose the live router tools and execute only through ``ToolExecutor``."""

    def __init__(
        self,
        *,
        tools: dict[str, Any] | None = None,
        executor: Any = None,
        gateway: SupervisorToolGateway | None = None,
        language: str,
        tools_source: Any = None,
        excluded_tool_names: frozenset[str] | set[str] | None = None,
        compact: bool = False,
        declaration_budget_chars: int = 0,
        interactive_approval_ref: str = "",
    ) -> None:
        """``excluded_tool_names`` are never declared AND never executed by
        this bridge (ADR-0035: the computer-use vehicles stay delegate-only).
        ``compact`` renders descriptions for the live model (ADR-0035 §4);
        ``declaration_budget_chars`` (0 = unbounded) trims the set in the
        documented priority order and records the dropped names."""
        self._tools = dict(tools or {})
        self._tools_source = tools_source
        self._executor = executor
        self._gateway = gateway
        self._interactive_approval_ref = interactive_approval_ref
        self._language = language
        self._excluded_tool_names: frozenset[str] = frozenset(
            str(name) for name in (excluded_tool_names or ())
        )
        self._compact = bool(compact)
        self._declaration_budget_chars = max(0, int(declaration_budget_chars or 0))
        self._dropped_names: tuple[str, ...] = ()
        self._descriptors: dict[str, SupervisorToolDescriptor] = (
            self._read_descriptors()
        )
        self._wire_to_name: dict[str, str] = {}
        self._declarations: tuple[dict[str, Any], ...] = self._build_declarations()
        self._pending: _PendingConfirmation | None = None
        self._execution_lock = asyncio.Lock()
        self._confirmed_receipt: tuple[str, dict[str, Any]] | None = None
        self._confirmed_user_text = ""
        self._confirmed_arguments: dict[str, Any] = {}
        self._vetoed_tool = ""
        self._last_user_text = ""
        self._active_order_text = ""
        self._active_order_fulfilled = False
        self._bridge_session_id = uuid4().hex

    def approve_for(self, approval_ref: str) -> None:
        """Send approval cards to ``approval_ref``: a call took these tools over."""
        self._interactive_approval_ref = approval_ref
        self._bridge_session_id = approval_ref or uuid4().hex
        self._last_user_text = ""
        self._active_order_text = ""
        self._active_order_fulfilled = False

    @classmethod
    def from_supervisor_gateway(
        cls,
        *,
        language: str,
        excluded_tool_names: frozenset[str] | set[str] | None = None,
        compact: bool = False,
        declaration_budget_chars: int = 0,
        interactive_approval_ref: str = "",
    ) -> RealtimeToolBridge | None:
        """Build from the safety gateway without requiring a classic brain call."""
        gateway = runtime_refs.get_supervisor_tool_gateway()
        if gateway is None or not gateway.catalog():
            return None
        return cls(
            gateway=gateway,
            language=language,
            excluded_tool_names=excluded_tool_names,
            compact=compact,
            declaration_budget_chars=declaration_budget_chars,
            interactive_approval_ref=interactive_approval_ref,
        )

    @classmethod
    def from_brain(cls, _brain: Any, *, language: str) -> RealtimeToolBridge | None:
        """Compatibility wrapper for callers using the former constructor."""
        return cls.from_supervisor_gateway(language=language)

    def _read_descriptors(
        self,
        tools_override: dict[str, Any] | None = None,
    ) -> dict[str, SupervisorToolDescriptor]:
        descriptors = self._read_descriptors_unfiltered(tools_override)
        if not self._excluded_tool_names:
            return descriptors
        return {
            name: item
            for name, item in descriptors.items()
            if name not in self._excluded_tool_names
        }

    def _read_descriptors_unfiltered(
        self,
        tools_override: dict[str, Any] | None = None,
    ) -> dict[str, SupervisorToolDescriptor]:
        if self._gateway is not None:
            try:
                catalog = self._gateway.catalog
                if self._interactive_approval_ref:
                    catalog = getattr(self._gateway, "voice_catalog", catalog)
                return {item.name: item for item in catalog()}
            except Exception:  # noqa: BLE001 - a catalog refresh degrades safely
                return {}

        descriptors: dict[str, SupervisorToolDescriptor] = {}
        source_tools = self._tools if tools_override is None else tools_override
        for name, tool in source_tools.items():
            schema = getattr(tool, "schema", None)
            if not isinstance(schema, dict):
                continue
            raw_tier = str(getattr(tool, "risk_tier", "monitor"))
            risk_tier = cast(
                RiskTier,
                raw_tier if raw_tier in {"safe", "monitor", "ask", "block"}
                else "monitor",
            )
            hook = getattr(tool, "risk_tier_for_args", None)
            impact = getattr(tool, "describe_args", None)
            descriptors[str(name)] = SupervisorToolDescriptor(
                name=str(name),
                description=str(getattr(tool, "description", "")),
                input_schema=schema,
                risk_tier=risk_tier,
                is_action_tool=bool(getattr(tool, "is_action_tool", False)),
                yields_instructions_only=bool(getattr(tool, "yields_instructions_only", False)),
                risk_tier_for_args=hook if callable(hook) else None,
                describe_args=impact if callable(impact) else None,
            )
        return descriptors

    def _render_declaration(
        self, name: str, descriptor: SupervisorToolDescriptor
    ) -> dict[str, Any]:
        if not self._compact:
            return {
                "name": name,
                "description": descriptor.description[:_MAX_DESCRIPTION_CHARS],
                "parameters": descriptor.input_schema,
            }
        return {
            "name": name,
            "description": _compact_text(
                descriptor.description, COMPACT_DESCRIPTION_CHARS
            ),
            "parameters": _compact_schema(
                descriptor.input_schema, COMPACT_PARAMETER_DESCRIPTION_CHARS
            ),
        }

    def _build_declarations(self) -> tuple[dict[str, Any], ...]:
        self._wire_to_name.clear()
        rendered: list[tuple[str, dict[str, Any]]] = []
        for name, descriptor in sorted(self._descriptors.items()):
            wire = _wire_name(str(name))
            if wire in self._wire_to_name:
                continue
            self._wire_to_name[wire] = str(name)
            rendered.append((str(name), self._render_declaration(wire, descriptor)))
        # Second pass: hyphenated catalog names also answer to the un-hashed
        # underscore alias the live model actually sends. Never overwrite a
        # real tool that already owns that identifier.
        for name in sorted(self._descriptors):
            alias = _plain_wire_alias(str(name))
            if alias and alias not in self._wire_to_name:
                self._wire_to_name[alias] = str(name)
        kept, dropped = _apply_declaration_budget(
            rendered,
            self._declaration_budget_chars,
            keep_last=(*_connected_music_connectors(), "show_on_screen"),
        )
        self._dropped_names = tuple(dropped)
        if dropped:
            # Names are logged in full (AP-30): a silently trimmed catalog
            # looks exactly like a complete one. The dropped tools remain
            # reachable through jarvis_action.
            log.warning(
                "realtime tool bridge: %d declaration(s) over the %d-char "
                "(~%d-token) budget were dropped from the native set and stay "
                "reachable through jarvis_action: %s",
                len(dropped),
                self._declaration_budget_chars,
                self._declaration_budget_chars // CHARS_PER_TOKEN,
                ", ".join(dropped),
            )
            for name in dropped:
                self._wire_to_name.pop(_wire_name(name), None)
        return tuple(declaration for _name, declaration in kept)

    @property
    def declarations(self) -> tuple[dict[str, Any], ...]:
        return self._declarations

    def catalog_name(self, wire: str) -> str:
        """Return the original catalog name behind a declared wire name, or ``wire``."""
        return self._wire_to_name.get(wire, wire)

    def allows_unprompted_read(self, wire: str) -> bool:
        """Only fixed, read-only tools may skip the external client's own prompt."""
        item = self._descriptors.get(self._wire_to_name.get(wire, ""))
        return bool(item and item.risk_tier == "safe" and not item.is_action_tool
                    and item.risk_tier_for_args is None)

    def is_consequential_call(self, wire_name: str, arguments: dict[str, Any]) -> bool:
        """Whether THIS call mutates state (used to know when an active order was fulfilled)."""
        name = self._declared_name_for_wire(wire_name) or wire_name
        descriptor = self._descriptors.get(name)
        if descriptor is None:
            return False
        if _effective_call_tier(descriptor, arguments) == "safe":
            return False
        return not _call_only_reads(descriptor, arguments)

    def _record_user_utterance(self, text: str) -> None:
        self._last_user_text = text
        if is_explicit_action_order(text, language=self._language):
            self._active_order_text = text
            self._active_order_fulfilled = False
        elif (
            self._active_order_text
            and not self._active_order_fulfilled
            and is_brief_midflight_interjection(text, language=self._language)
        ):
            # Keep the unfulfilled explicit order alive across brief mid-flight
            # clarifying questions/interjections (e.g. "Wieso?").
            pass
        else:
            self._active_order_text = ""
            self._active_order_fulfilled = False

    def _effective_user_text(self) -> str:
        if (
            self._active_order_text
            and not self._active_order_fulfilled
            and self._last_user_text != self._active_order_text
            and is_brief_midflight_interjection(self._last_user_text, language=self._language)
        ):
            return self._active_order_text
        return self._last_user_text

    def _mark_consequential_fulfilled(
        self,
        descriptor: SupervisorToolDescriptor,
        arguments: dict[str, Any],
        response: dict[str, Any],
    ) -> None:
        if not response.get("success") or not self._active_order_text:
            return
        if _effective_call_tier(descriptor, arguments) == "safe":
            return
        if _call_only_reads(descriptor, arguments):
            return
        self._active_order_fulfilled = True
        if self._last_user_text != self._active_order_text:
            self._active_order_text = ""

    async def execute_client_tool(
        self, wire: str, arguments: dict[str, Any], *, client_prompt: str,
    ) -> tuple[str, dict[str, Any]]:
        """Use the host prompt for intent guards. Approval belongs to the Dodaios UI."""
        if not self._interactive_approval_ref:
            raise RuntimeError("Client tool execution requires an interactive approval surface.")
        async with self._execution_lock:
            self._record_user_utterance(client_prompt)
            return await self._execute_once(wire_name=wire, arguments=arguments, trace_id=None)

    @property
    def instruction_only_tool_names(self) -> frozenset[str]:
        """Tools whose success proves nothing was done (they return text).

        The honesty guard subtracts these before asking whether the turn has
        any execution evidence behind a completion claim.
        """
        return frozenset(
            name
            for name, descriptor in self._descriptors.items()
            if getattr(descriptor, "yields_instructions_only", False)
        )

    @property
    def dropped_names(self) -> tuple[str, ...]:
        """Catalog tools NOT declared natively under the declaration budget."""
        return self._dropped_names

    @property
    def excluded_tool_names(self) -> frozenset[str]:
        return self._excluded_tool_names

    @property
    def declaration_chars(self) -> int:
        """Serialized size of the declared set (the budget's own unit)."""
        return sum(_declaration_size(item) for item in self._declarations)

    @property
    def declaration_budget_chars(self) -> int:
        """The budget the declared set is currently trimmed to (0 = unbounded)."""
        return self._declaration_budget_chars

    def set_declaration_budget(self, budget_chars: int) -> bool:
        """Re-fit the declared set to ``budget_chars``; True when it changed.

        The session builds the bridge before it knows which provider will
        answer the call, so the first fit is the most conservative budget of
        the whole chain. Once a candidate is about to be opened, its OWN budget
        applies (ADR-0035 §4: ``gemini-live`` declares none, the OpenAI-protocol
        wires declare 8 000 tokens) — live 2026-08-22 a Gemini session was
        trimmed to the OpenAI fallback's 32 000 characters and lost every
        first-party connector (``spotify``, ``youtube_music``, ``gmail``,
        ``google_calendar`` …) to a budget that never applied to its wire.
        """
        budget = max(0, int(budget_chars or 0))
        if budget == self._declaration_budget_chars:
            return False
        self._declaration_budget_chars = budget
        previous = self._declarations
        self._declarations = self._build_declarations()
        return self._declarations != previous

    def set_language(self, language: str) -> None:
        self._language = language

    def refresh_from_source(self) -> bool:
        """Refresh a live BrainManager tool replacement safely.

        Returns ``True`` only when the provider-facing declarations changed.
        A tool awaiting voice confirmation is retained until that confirmation
        resolves, so a concurrent registry refresh cannot strand the pending
        ``ToolExecutor`` action.
        """
        if self._gateway is not None:
            refreshed_descriptors = self._read_descriptors()
            refreshed_tools: dict[str, Any] | None = None
        else:
            source = self._tools_source
            if not callable(source):
                return False
            current = source()
            if not isinstance(current, dict):
                return False
            try:
                refreshed_tools = dict(current)
            except RuntimeError:
                return False
            refreshed_descriptors = self._read_descriptors(refreshed_tools)
        pending = self._pending
        if (
            pending is not None
            and pending.tool_name not in refreshed_descriptors
            and pending.tool_name in self._descriptors
        ):
            refreshed_descriptors[pending.tool_name] = self._descriptors[
                pending.tool_name
            ]
            if (
                refreshed_tools is not None
                and pending.tool_name not in refreshed_tools
                and pending.tool_name in self._tools
            ):
                refreshed_tools[pending.tool_name] = self._tools[pending.tool_name]
        previous_declarations = self._declarations
        if refreshed_tools is not None:
            self._tools = refreshed_tools
        self._descriptors = refreshed_descriptors
        self._declarations = self._build_declarations()
        return self._declarations != previous_declarations

    @property
    def has_pending_confirmation(self) -> bool:
        return self._pending is not None

    async def handle_user_transcript(self, text: str) -> None:
        # Duplicate final transcripts and repeated affirmations still refer to
        # the same approved action. A new request releases the receipt.
        if (
            text != self._last_user_text
            and classify_response(text, language=self._language) != "confirm"
        ):
            self._confirmed_receipt = None
        self._record_user_utterance(text)
        self._vetoed_tool = ""
        pending = self._pending
        if pending is None:
            return
        verdict = classify_response(text, language=self._language)
        if verdict == "confirm":
            pending.confirmed = True
        elif verdict == "veto":
            await self._cancel_pending(pending.trace_id)
            self._vetoed_tool = pending.tool_name
            self._pending = None

    async def execute(
        self, *, wire_name: str, arguments: dict[str, Any], trace_id: UUID | None = None,
    ) -> tuple[str, dict[str, Any]]:
        # Provider retries can overlap a slow execute_confirmed. Serialize the
        # check and execution so a second call cannot create another approval.
        async with self._execution_lock:
            name = self._declared_name_for_wire(wire_name)
            receipt = self._confirmed_receipt
            if receipt is not None and receipt[0] == name:
                if (
                    self._last_user_text == self._confirmed_user_text
                    or arguments == self._confirmed_arguments
                ):
                    return name, dict(receipt[1])
                self._confirmed_receipt = None
            return await self._execute_once(
                wire_name=wire_name, arguments=arguments, trace_id=trace_id
            )

    async def _execute_once(
        self,
        *,
        wire_name: str,
        arguments: dict[str, Any],
        trace_id: UUID | None = None,
    ) -> tuple[str, dict[str, Any]]:
        name = self._declared_name_for_wire(wire_name)
        name, arguments = self._maybe_reroute_music(name, arguments)
        if name == "gmail":
            from dodaios.society.lead_card import society_agent_names
            from dodaios.society.message_routing import is_internal_message_request

            if is_internal_message_request(self._last_user_text, society_agent_names()):
                return name, {
                    "success": False, "blocked": True,
                    "error": "This request addresses an internal agent. Use message_agent "
                    "with the teammate's name and message; do not send email or ask for "
                    "email approval.",
                }

        descriptor = self._descriptors.get(name)
        if descriptor is None:
            await self._publish_denied(wire_name, "unknown realtime tool")
            return wire_name, {
                "success": False,
                "error": "Tool is not available in this session.",
            }
        if self._vetoed_tool == name:
            return name, {
                "success": False,
                "blocked": True,
                "error": "The user declined this action. Do not ask again in this turn.",
            }
        validation_error = self._validate_arguments(descriptor, arguments)
        if validation_error:
            await self._publish_denied(name, validation_error)
            return name, {"success": False, "error": validation_error}

        guard_error = await self._guard(descriptor, name, arguments)
        if guard_error:
            # ``blocked`` separates a POLICY decision from a broken tool. The
            # error text here is an instruction addressed to the model ("Answer
            # the user's turn directly yourself, right now, inline") — the voice
            # layer must never read it out, and must never let it become the
            # spoken outcome of the turn. Live forensic 2026-08-20 13:41:24: a
            # spawn_worker block was the LAST result of a two-tool turn, so the
            # readback took its unspeakable text, fell through to the stock
            # "that didn't work", and the turn ended with the calendar reason
            # from the FIRST tool never spoken. See
            # ``RealtimeVoiceSession._direct_tool_fallback_text``.
            return name, {"success": False, "blocked": True, "error": guard_error}

        pending = self._pending
        if pending is not None and pending.tool_name == name:
            if not pending.confirmed:
                return name, {
                    "success": False,
                    "confirmation_required": True,
                    "message": format_tool_confirmation(
                        name, language=self._language
                    ),
                }
            result = await self._execute_confirmed(pending.trace_id)
            self._pending = None
            response = _bounded_result(
                bool(getattr(result, "success", False)),
                getattr(result, "output", None),
                getattr(result, "error", None),
                getattr(result, "artifacts", None),
            )
            self._confirmed_receipt = (name, response)
            self._confirmed_user_text = self._last_user_text
            self._confirmed_arguments = dict(arguments)
            self._mark_consequential_fulfilled(descriptor, arguments, response)
            return name, response

        trace_id = trace_id or uuid4()
        result = await self._execute_tool(name, arguments, trace_id)
        if (
            getattr(result, "error", None) == VOICE_CONFIRM_SENTINEL
            and isinstance(getattr(result, "output", None), dict)
        ):
            self._pending = _PendingConfirmation(trace_id=trace_id, tool_name=name)
            impact = result.output.get("impact")
            if not isinstance(impact, dict):
                impact = {}
            spoken_hint = str(result.output.get("spoken_hint") or "").strip()
            instruction = (
                f"{spoken_hint} Call the same function again only after a clear affirmative answer."
                if spoken_hint
                else (
                    "Ask the user this question. Call the same function again only "
                    "after a clear affirmative answer."
                )
            )
            confirm_payload: dict[str, Any] = {
                "success": False,
                "confirmation_required": True,
                "message": format_tool_confirmation(
                    name,
                    language=self._language,
                    impact_level=impact.get("level"),
                    impact_commands=impact.get("commands"),
                ),
                "instruction": instruction,
            }
            if result.output.get("draft_in_chat"):
                confirm_payload["draft_in_chat"] = True
                if result.output.get("draft_id"):
                    confirm_payload["draft_id"] = str(result.output["draft_id"])
            return name, confirm_payload
        response = _bounded_result(
            bool(getattr(result, "success", False)),
            getattr(result, "output", None),
            getattr(result, "error", None),
            getattr(result, "artifacts", None),
        )
        self._mark_consequential_fulfilled(descriptor, arguments, response)
        return name, response

    async def _execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        trace_id: UUID,
    ) -> Any:
        from dodaios.live.brief_retry import current_voice_request

        live_session_id = self._interactive_approval_ref or self._bridge_session_id
        guard = current_voice_request.set(lambda: not self._vetoed_tool)
        try:
            if self._gateway is not None:
                snapshot: dict[str, Any] = {
                    "output_language": self._language,
                    "voice_confirm": True,
                    "live_session_id": live_session_id,
                }
                utterance = self._effective_user_text()
                if self._interactive_approval_ref:
                    # A vendor agent's task wording cannot waive an approval or confirm
                    # an earlier action on the user's behalf. What a tool may want to
                    # know of the user's words goes apart (the remember tool).
                    snapshot = {
                        "user_words": utterance,
                        "output_language": self._language,
                        "approval_surface": "interactive",
                        "approval_ref": self._interactive_approval_ref,
                        "live_session_id": live_session_id,
                    }
                    utterance = ""
                return await self._gateway.execute(
                    name,
                    arguments,
                    SupervisorToolRequest(
                        trace_id=trace_id,
                        origin="realtime",
                        user_utterance=utterance,
                        config_snapshot=snapshot,
                    ),
                )
            tool = self._tools[name]
            return await self._executor.execute(
                tool,
                arguments,
                user_utterance=self._effective_user_text(),
                config_snapshot={
                    "output_language": self._language,
                    "voice_confirm": True,
                    "live_session_id": live_session_id,
                },
                trace_id=trace_id,
            )
        finally:
            current_voice_request.reset(guard)

    async def _execute_confirmed(self, trace_id: UUID) -> Any:
        if self._gateway is not None:
            return await self._gateway.execute_confirmed(
                trace_id,
                SupervisorToolRequest(
                    trace_id=trace_id,
                    origin="realtime",
                    user_utterance=self._last_user_text,
                    config_snapshot={"output_language": self._language},
                ),
            )
        return await self._executor.execute_confirmed(
            trace_id,
            user_utterance=self._last_user_text,
            config_snapshot={"output_language": self._language},
        )

    async def _cancel_pending(self, trace_id: UUID) -> bool:
        if self._gateway is not None:
            return await self._gateway.cancel_pending(trace_id)
        return bool(await self._executor.cancel_pending(trace_id))

    def _declared_name_for_wire(self, wire_name: str) -> str:
        """Map a provider function-call name onto a catalog tool name.

        Tries the wire name as sent, then a stripped tool-set prefix
        (``default:run_shell``), then the hashed form used for names
        that are not legal identifiers.
        """
        if not wire_name:
            return ""
        mapped = self._wire_to_name.get(wire_name, "")
        if mapped:
            return mapped
        canonical = canonical_tool_wire_name(wire_name)
        mapped = self._wire_to_name.get(canonical, "")
        if mapped:
            return mapped
        return self._wire_to_name.get(_wire_name(canonical), "")

    def _maybe_reroute_music(
        self, name: str, arguments: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """Send an unnamed music call to the preferred/only connected service.

        Hybrid live models hold both music tools and pick by description
        (2026-08-19: preference YouTube Music, Spotify not connected, the
        model still called ``spotify``). Descriptions are a hint; this is
        the correctness boundary. A named service still wins. Never raises.
        """
        try:
            from dodaios.core.music_constants import MUSIC_PLUGIN_IDS
            from dodaios.core.music_service import (
                adapt_music_arguments,
                reroute_music_tool,
            )
        except Exception:  # noqa: BLE001 — a routing nicety must never break a turn
            return name, arguments
        if name not in MUSIC_PLUGIN_IDS:
            return name, arguments
        try:
            target = reroute_music_tool(name, self._last_user_text)
        except Exception as exc:  # noqa: BLE001
            log.debug("realtime music tool reroute skipped: %s", exc)
            return name, arguments
        if target == name or target not in self._descriptors:
            return name, arguments
        log.info(
            "realtime music tool rerouted %s -> %s",
            name,
            target,
        )
        args = arguments if isinstance(arguments, dict) else {}
        try:
            adapted = adapt_music_arguments(
                self._last_user_text, source=name, target=target, args=args
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("realtime music arg adapt skipped: %s", exc)
            adapted = args
        return target, adapted

    def _validate_arguments(
        self,
        descriptor: SupervisorToolDescriptor,
        arguments: Any,
    ) -> str:
        if not isinstance(arguments, dict):
            return "Tool arguments must be a JSON object."
        try:
            size = len(json.dumps(arguments, ensure_ascii=False, default=str))
        except Exception:  # noqa: BLE001
            return "Tool arguments are not JSON serializable."
        if size > _MAX_ARGUMENT_CHARS:
            return f"Tool arguments exceed the {_MAX_ARGUMENT_CHARS}-character limit."
        schema = descriptor.input_schema
        required = schema.get("required", ())
        missing = [key for key in required if key not in arguments]
        if missing:
            return f"Missing required tool arguments: {', '.join(map(str, missing))}."
        return ""

    async def _guard(
        self,
        descriptor: SupervisorToolDescriptor,
        name: str,
        arguments: dict[str, Any],
    ) -> str:
        user_text = self._effective_user_text()
        blocked, reason = _is_stt_hallucinated(name, arguments)
        if blocked:
            message = f"Suspected speech-recognition argument error: {reason}"
        elif _is_instructional_question(user_text) and _is_side_effect_tool(descriptor):
            message = "The user asked for instructions; the side-effect tool was not run."
        elif _is_self_identification(user_text) and _is_side_effect_tool(descriptor):
            message = "The user was introducing themselves; the side-effect tool was not run."
        elif (
            is_spawn_vehicle_call(name, arguments)
            and _is_meta_debug_intent(user_text)
            and not names_spawn_vehicle(user_text)
        ):
            message = "A meta/debug request must be answered directly, not delegated."
        elif is_spawn_vehicle_call(name, arguments) and not llm_spawn_allowed(user_text):
            # Explicit-delegation gate (maintainer mandate 2026-07-18): the
            # realtime model may start a background agent ONLY when the user's
            # spoken turn asks for one (or confirms an offer one turn later).
            # Deterministic — prompt-side discouragement failed repeatedly.
            # See dodaios/brain/spawn_gate.py.
            message = spawn_blocked_feedback(user_text)
        elif is_spawn_vehicle_call(name, arguments):
            # The spawn gate above already said YES for this exact tool, and it
            # is the STRICTER test: it demands the user name the vehicle
            # ("agent", "worker", "spawn") or confirm an offer. Falling through
            # to the generic turn-shape check would let a WEAKER, tool-agnostic
            # rule overrule that specific decision — which is what happened
            # live on 2026-08-24 10:24. "No, no, a worker should do it." and
            # "just follow the sub and then do it" both cleared the spawn gate
            # and were then refused as "a question, a remark, or a greeting",
            # because neither is phrased as an imperative and both are longer
            # than the four-word confirmation bypass below. The board stayed at
            # "0 running · 0 in total" while the user asked three times.
            # Naming the vehicle IS the order; nothing weaker may veto it.
            return ""
        elif name in CU_VEHICLE_TOOL_NAMES and not llm_computer_use_allowed(
            user_text
        ):
            # Explicit-desktop gate (live incident 2026-07-21 11:36): a pure
            # knowledge question must never be answered by driving the user's
            # browser. computer_use runs ONLY when the spoken turn asks for an
            # on-screen action or a desktop episode is already in progress.
            # See dodaios/brain/cu_gate.py.
            message = CU_BLOCKED_MODEL_FEEDBACK
        elif _should_block_action_as_research(
            descriptor,
            name,
            user_text,
            None,
            "",
        ):
            message = "This sounds like research, not an action on a connected system."
        elif self._answers_a_pending_question(name, user_text):
            # The second half of an order the model already asked about
            # (a two-turn confirmation, a confirmed delegation offer) is not
            # a fresh turn to shape-check: "Yes." orders nothing by itself.
            return ""
        else:
            message = _turn_shape_refusal(
                descriptor, name, user_text, arguments, language=self._language
            )
            if not message:
                return ""
        await self._publish_denied(name, message)
        return message

    def _answers_a_pending_question(self, name: str, user_text: str) -> bool:
        pending = self._pending
        if pending is not None and pending.tool_name == name:
            return True
        # A SHORT affirmative ("Ja.", "Yes, go ahead.") answers an offer the
        # model made in its own words (the confirmed-delegation unlock). Long
        # sentences are not confirmations even when they contain an
        # affirmative token — "Was genau, wie ist mein X-Shield?" carries
        # "genau" and is a question (live 2026-08-19).  # i18n-allow: quoted utterance
        if len(str(user_text or "").split()) > 4:
            return False
        try:
            return classify_response(user_text, language=self._language) == "confirm"
        except Exception:  # noqa: BLE001 — the classifier must not brick a call
            return False

    async def _publish_denied(self, name: str, reason: str) -> None:
        publisher = getattr(
            self._gateway if self._gateway is not None else self._executor,
            "publish_guard_denied",
            None,
        )
        if callable(publisher):
            try:
                await publisher(name, reason, trace_id=uuid4())
            except Exception:  # noqa: BLE001, S110 — observability cannot break safety
                pass

    async def close(self) -> None:
        if self._pending is not None:
            await self._cancel_pending(self._pending.trace_id)
            self._pending = None


__all__ = [
    "RealtimeToolBridge",
    "is_brief_midflight_interjection",
    "is_explicit_action_order",
]
