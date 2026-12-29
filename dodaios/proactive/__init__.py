"""Cross-connector proactive intelligence package.

Lightweight public surface with lazy submodule exports so importing
:mod:`dodaios.proactive` never opens SQLite, touches the keyring, or performs
network I/O on the boot critical path.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dodaios.proactive.collectors import (
        CONNECTOR_TOPIC_PLUGINS,
        ConnectorCollector,
        relevant_connected_sources,
    )
    from dodaios.proactive.detectors import run_detectors
    from dodaios.proactive.engine import (
        ProactiveEngine,
        get_engine,
        reset_engine,
        run_scan_now,
    )
    from dodaios.proactive.framer import (
        build_framing_prompt,
        deterministic_frame,
        frame_insight,
        resolve_user_language,
        validate_framed_output,
    )
    from dodaios.proactive.models import (
        DETECTOR_IDS,
        FEEDBACK_OUTCOMES,
        PROACTIVE_INSIGHT_KIND,
        PROACTIVE_INSIGHT_RESOLVED_KIND,
        ActionOption,
        CalendarEvent,
        ConnectorSnapshot,
        ContactRecord,
        CycleReport,
        EvidenceRef,
        GateDecision,
        InboundMessage,
        InsightCandidate,
        ProactiveInsight,
        TrackedWorkItem,
        compute_change_epoch,
    )
    from dodaios.proactive.scoring import (
        GateContext,
        evaluate_candidate,
        select_cycle_decisions,
    )
    from dodaios.proactive.store import ProactiveStore
    from dodaios.proactive.synthesizer import (
        SYNTHESIS_CATEGORY,
        SYNTHESIS_DETECTOR_ID,
        prepare_insight_draft,
        synthesize_candidates,
    )

_LAZY: dict[str, tuple[str, str]] = {
    "CONNECTOR_TOPIC_PLUGINS": ("dodaios.proactive.collectors", "CONNECTOR_TOPIC_PLUGINS"),
    "ConnectorCollector": ("dodaios.proactive.collectors", "ConnectorCollector"),
    "relevant_connected_sources": ("dodaios.proactive.collectors", "relevant_connected_sources"),
    "run_detectors": ("dodaios.proactive.detectors", "run_detectors"),
    "ProactiveEngine": ("dodaios.proactive.engine", "ProactiveEngine"),
    "get_engine": ("dodaios.proactive.engine", "get_engine"),
    "reset_engine": ("dodaios.proactive.engine", "reset_engine"),
    "run_scan_now": ("dodaios.proactive.engine", "run_scan_now"),
    "build_framing_prompt": ("dodaios.proactive.framer", "build_framing_prompt"),
    "deterministic_frame": ("dodaios.proactive.framer", "deterministic_frame"),
    "frame_insight": ("dodaios.proactive.framer", "frame_insight"),
    "resolve_user_language": ("dodaios.proactive.framer", "resolve_user_language"),
    "validate_framed_output": ("dodaios.proactive.framer", "validate_framed_output"),
    "DETECTOR_IDS": ("dodaios.proactive.models", "DETECTOR_IDS"),
    "FEEDBACK_OUTCOMES": ("dodaios.proactive.models", "FEEDBACK_OUTCOMES"),
    "PROACTIVE_INSIGHT_KIND": ("dodaios.proactive.models", "PROACTIVE_INSIGHT_KIND"),
    "PROACTIVE_INSIGHT_RESOLVED_KIND": (
        "dodaios.proactive.models",
        "PROACTIVE_INSIGHT_RESOLVED_KIND",
    ),
    "ActionOption": ("dodaios.proactive.models", "ActionOption"),
    "CalendarEvent": ("dodaios.proactive.models", "CalendarEvent"),
    "ConnectorSnapshot": ("dodaios.proactive.models", "ConnectorSnapshot"),
    "ContactRecord": ("dodaios.proactive.models", "ContactRecord"),
    "CycleReport": ("dodaios.proactive.models", "CycleReport"),
    "EvidenceRef": ("dodaios.proactive.models", "EvidenceRef"),
    "GateDecision": ("dodaios.proactive.models", "GateDecision"),
    "InboundMessage": ("dodaios.proactive.models", "InboundMessage"),
    "InsightCandidate": ("dodaios.proactive.models", "InsightCandidate"),
    "ProactiveInsight": ("dodaios.proactive.models", "ProactiveInsight"),
    "TrackedWorkItem": ("dodaios.proactive.models", "TrackedWorkItem"),
    "compute_change_epoch": ("dodaios.proactive.models", "compute_change_epoch"),
    "GateContext": ("dodaios.proactive.scoring", "GateContext"),
    "evaluate_candidate": ("dodaios.proactive.scoring", "evaluate_candidate"),
    "select_cycle_decisions": ("dodaios.proactive.scoring", "select_cycle_decisions"),
    "ProactiveStore": ("dodaios.proactive.store", "ProactiveStore"),
    "SYNTHESIS_CATEGORY": ("dodaios.proactive.synthesizer", "SYNTHESIS_CATEGORY"),
    "SYNTHESIS_DETECTOR_ID": ("dodaios.proactive.synthesizer", "SYNTHESIS_DETECTOR_ID"),
    "prepare_insight_draft": ("dodaios.proactive.synthesizer", "prepare_insight_draft"),
    "synthesize_candidates": ("dodaios.proactive.synthesizer", "synthesize_candidates"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(importlib.import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


__all__ = [
    "CONNECTOR_TOPIC_PLUGINS",
    "DETECTOR_IDS",
    "FEEDBACK_OUTCOMES",
    "PROACTIVE_INSIGHT_KIND",
    "PROACTIVE_INSIGHT_RESOLVED_KIND",
    "SYNTHESIS_CATEGORY",
    "SYNTHESIS_DETECTOR_ID",
    "ActionOption",
    "CalendarEvent",
    "ConnectorCollector",
    "ConnectorSnapshot",
    "ContactRecord",
    "CycleReport",
    "EvidenceRef",
    "GateContext",
    "GateDecision",
    "InboundMessage",
    "InsightCandidate",
    "ProactiveEngine",
    "ProactiveInsight",
    "ProactiveStore",
    "TrackedWorkItem",
    "build_framing_prompt",
    "compute_change_epoch",
    "deterministic_frame",
    "evaluate_candidate",
    "frame_insight",
    "get_engine",
    "prepare_insight_draft",
    "relevant_connected_sources",
    "reset_engine",
    "resolve_user_language",
    "run_detectors",
    "run_scan_now",
    "select_cycle_decisions",
    "synthesize_candidates",
    "validate_framed_output",
]
