"""MissionDecomposer — User-Prompt -> MissionPlan (1-5 parallel tasks).

Heuristic (Plan §"Decision-MVP"):
- Mission < 200 characters OR only 1 external_system_marker -> 1-Step-Plan
  without an LLM call (deterministic, cheap, low-latency).
- Otherwise: BrainManager (Opus 4.7) with JSON-output prompt -> Pydantic post-parse.

Rationale for in-process execution via BrainManager (NOT subprocess like Worker/Critic):
- Decomposer is orchestrator-internal, not a worktree-isolated Worker.
- It produces plan metadata, not code diffs.
- Cost is tracked via the existing BrainManager cost hook (Phase 5).
- Latency: once per mission ~1-2s, acceptable.

Output: `MissionPlan` Pydantic model. After successful decomposition
the caller (Orchestrator) publishes the `MissionPlanReady` event.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ..ids import uuid7_str

logger = logging.getLogger(__name__)


# Heuristic thresholds
SHORT_PROMPT_CHAR_LIMIT: Final[int] = 200
# A plan may describe more independent work than one mission should start at
# once. Controller.MAX_WORKERS_PER_MISSION remains the runtime resource cap.
MAX_STEPS: Final[int] = 10

# External-system markers (from ADR-0011 §2 + BrainRoutingConfig)
EXTERNAL_SYSTEM_MARKERS: Final[tuple[str, ...]] = (
    "github", "gitlab", "git ", "PR ", "pull request", "issue",
    "repository", "repo ", "branch", "commit", "merge",
    "linear", "jira", "notion", "slack", "discord",
    "browser", "url", "http", "scrape", "crawl",
)


# Repo-affinity markers — when ANY of these appear in a step prompt we
# keep the full git worktree (needs_repo=True) even though the step would
# otherwise qualify for a lean workspace. This is the conservative guard for
# the lean path: the moment a task smells like it touches THIS repo's code
# (a path, a file extension, a git/branch/commit mention, a refactor/bugfix
# verb) we must not strip its checkout. When in any doubt → full worktree.
#
# Deliberately a SUPERSET-aware companion to EXTERNAL_SYSTEM_MARKERS (which is
# about *whether* to split into multiple steps); this regex is about *whether*
# a step needs the codebase on disk. It never weakens multi-step
# classification and is the hard guard when an LLM labels source work as lean.
_REPO_AFFINITY_RE: Final = re.compile(
    r"""
    \b(?:
        git | commit | commits | merge | rebase
      | pyproject | requirements\.txt | codebase | code[ -]?base
      | source[ -]?checkout | source[ -]?tree | working[ -]?tree | worktree
      | refactor | refactors | refactoring
      | bugfix | bug[ -]?fix | hotfix
    )\b
    | \b(?:this|our|current|local|personal[ -]?jarvis)\s+
        (?:repo(?:sitory)?|code[ -]?base|source|project)\b
    | \b(?:modify|change|edit|fix|refactor|implement|add|remove|update|test)\b
        [^.]{0,80}\b(?:repo(?:sitory)?|code[ -]?base|source(?:[ -]?code)?|project[ -]?files?)\b
    | \bfix(?:es|ed|ing)?\b[^.]*\bbug\b   # "fix the bug", "fixing a nasty bug"
    | \bdodaios/                           # an in-repo path reference
    | \b[\w./-]+\.(?:py|ts|tsx|js|jsx|toml|cfg|ini|yaml|yml|sql|sh|ps1)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Positive evidence that a task can run without the Dodaios checkout.
# Connected services are remote capabilities; standalone artifacts are lean
# only when an artifact action and artifact noun occur near each other. This
# positive-evidence rule is intentional: an ambiguous prompt such as "improve
# performance" stays source-dependent and fails early in a copied install
# instead of launching a worker into an empty repository.
_STANDALONE_SERVICE_RE: Final = re.compile(
    r"\b(?:"
    r"github|gitlab|slack|discord|notion|jira|linear|mcp|"
    r"browser|https?|url|website|web[ -]?page|scrape|crawl|"
    r"email|calendar|google[ -]?drive|google[ -]?docs|google[ -]?sheets"
    r")\b",
    re.IGNORECASE,
)
_STANDALONE_ACTION_RE: Final = re.compile(
    r"\b(?:"
    r"create|write|draft|generate|prepare|render|make|produce|"
    r"research|summari[sz]e|compare|list|find|search|"
    r"erstelle|erstellen|schreibe|"  # i18n-allow: German input vocabulary
    r"schreiben|entwirf|generiere|"  # i18n-allow: German input vocabulary
    r"bereite|rendere|recherchiere|"  # i18n-allow: German input vocabulary
    r"fasse|vergleiche|liste|finde|suche|"  # i18n-allow: German input vocabulary
    r"crea|crear|escribe|escribir|redacta|genera|prepara|"
    r"renderiza|investiga|resume|compara|lista|busca|"
    r"cria|criar|escreve|escrever|redige|gera|gerar|prepara|preparar|"  # i18n-allow
    r"pesquisa|pesquisar|resumir|comparar|listar|procura|procurar"  # i18n-allow
    r")\b",
    re.IGNORECASE,
)
_STANDALONE_ARTIFACT_RE: Final = re.compile(
    r"\b(?:"
    r"standalone|report|summary|document|file|artifact|"
    r"html|markdown|csv|json|spreadsheet|presentation|slides?|"
    r"image|video|audio|poster|email|table|checklist|news|weather|"
    r"datei|bericht|zusammenfassung|"  # i18n-allow: German input vocabulary
    r"dokument|tabelle|nachrichten|wetter|"  # i18n-allow: German input vocabulary
    r"archivo|informe|resumen|documento|tabla|noticias|clima|"
    r"ficheiro|relatório|relatorio|resumo|tabela|notícias|noticias|tempo"  # i18n-allow
    r")\b",
    re.IGNORECASE,
)


def _has_repo_affinity(prompt: str) -> bool:
    """True when the prompt points at THIS repo's code (keep full worktree)."""
    return _REPO_AFFINITY_RE.search(prompt) is not None


def _has_standalone_affinity(prompt: str) -> bool:
    """True when the prompt has positive evidence it needs no source tree."""
    if _STANDALONE_SERVICE_RE.search(prompt) is not None:
        return True
    actions = tuple(_STANDALONE_ACTION_RE.finditer(prompt))
    artifacts = tuple(_STANDALONE_ARTIFACT_RE.finditer(prompt))
    return any(
        abs(action.start() - artifact.start()) <= 120
        for action in actions
        for artifact in artifacts
    )


def _workspace_requirement(prompt: str) -> bool | None:
    """Return True for source, False for lean, or None when ambiguous.

    Source evidence wins over standalone evidence. This makes remote-service
    tasks portable while keeping ambiguous work fail-closed.
    """
    if _has_repo_affinity(prompt):
        return True
    if _has_standalone_affinity(prompt):
        return False
    return None


# Type for a brain caller (compatible with BrainManager.generate).
BrainCallerFn = Callable[[str], Awaitable[str]]


class Step(BaseModel):
    """A single worker task within a mission."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_id: str = Field(default_factory=uuid7_str)
    slug: str  # short kebab-case for worktree naming (e.g. "refactor-auth")
    prompt: str  # complete instruction for the worker
    purpose: str = Field(default="", max_length=500)
    expected_deliverable: str = Field(default="", max_length=500)
    # Advisory classification only. Existing per-tool permission checks remain
    # authoritative for sensitive and externally consequential actions.
    approval_risk: Literal["routine", "sensitive", "external"] = "routine"
    # Exact tool names from the mission-scoped broker. Workers fail closed if
    # any required tool is not present in their short-lived grant.
    capability_requirements: tuple[str, ...] = Field(default=(), max_length=16)
    worker_cli: Literal["claude", "codex"] = "claude"
    # Empty string = "use whatever the worker's primary provider configures".
    # ClaudeDirectWorker overrides this with primary.model from
    # [brain.providers.claude-api]; CodexDirectWorker omits --model when
    # empty (relies on ~/.codex/config.toml default). Previously hardcoded
    # to "sonnet", which is rejected by Codex on ChatGPT-OAuth accounts
    # (HTTP 400). See docs/jarvis-agents-spawn-failure-analysis-2026-05-18.md.
    model: str = ""
    allowed_tools: str = "Read,Edit,Write,Bash,Grep,Glob"
    # Whether this step needs a full git worktree of the Dodaios repo
    # as its workspace. Default True keeps every existing path byte-compatible:
    # old persisted plan payloads (which never carried the field) deserialize
    # fine, and any step the decomposer does NOT explicitly classify as a lean
    # external-artifact task gets the full, isolated worktree it always had.
    #
    # When False the orchestrator hands the worker a LEAN workspace — a fresh
    # empty `git init` repo with one initial commit — instead of a checkout of
    # the whole codebase. This is reserved for steps that use connected services
    # or produce standalone deliverables ("create an HTML file with today's
    # news") and have no affinity to this repo's code. Cloning and exploring the
    # repo otherwise burned 10+ minutes and >1.3M input tokens before a trivial
    # write (live mission 019eb17d, 2026-06-10).
    needs_repo: bool = True
    dependencies: tuple[str, ...] = ()


class MissionPlan(BaseModel):
    """Complete mission split into 1..MAX_STEPS parallel tasks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    n_workers: int = Field(ge=1, le=MAX_STEPS)
    expected_output: str = ""

    @model_validator(mode="after")
    def validate_dependencies(self) -> MissionPlan:
        """Reject unknown, self-referential, duplicate, and cyclic step edges."""
        by_slug = {step.slug: step for step in self.steps}
        if len(by_slug) != len(self.steps):
            raise ValueError("step slugs must be unique")
        if len({step.task_id for step in self.steps}) != len(self.steps):
            raise ValueError("step task ids must be unique")
        graph: dict[str, tuple[str, ...]] = {}
        for step in self.steps:
            if len(set(step.dependencies)) != len(step.dependencies):
                raise ValueError(f"duplicate dependency for step {step.slug!r}")
            for dependency in step.dependencies:
                if dependency not in by_slug:
                    raise ValueError(f"unknown dependency {dependency!r} for step {step.slug!r}")
                if dependency == step.slug:
                    raise ValueError(f"step {step.slug!r} cannot depend on itself")
            graph[step.slug] = step.dependencies
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(slug: str) -> None:
            if slug in visiting:
                raise ValueError("step dependencies must be acyclic")
            if slug in visited:
                return
            visiting.add(slug)
            for dependency in graph[slug]:
                visit(dependency)
            visiting.remove(slug)
            visited.add(slug)

        for slug in graph:
            visit(slug)
        return self

    @model_validator(mode="after")
    def validate_capability_requirements(self) -> MissionPlan:
        """Reject malformed broker requirements before any worker is started."""
        for step in self.steps:
            requirements = step.capability_requirements
            if len(set(requirements)) != len(requirements):
                raise ValueError(f"duplicate capability requirement for step {step.slug!r}")
            if any(not name or name != name.strip() or len(name) > 160 for name in requirements):
                raise ValueError(f"invalid capability requirement for step {step.slug!r}")
        return self


class MissionDecomposer:
    """Wrapper around BrainManager for mission decomposition.

    When `brain=None` the decomposer operates in heuristic-only mode — all
    missions are returned as a 1-step plan (useful for tests and for the
    bootstrap path before BrainManager is ready).
    """

    def __init__(self, *, brain: BrainCallerFn | None = None) -> None:
        self._brain = brain

    async def decompose(self, mission_prompt: str) -> MissionPlan:
        """User-Prompt -> MissionPlan.

        Heuristic path (no LLM):
        - prompt < SHORT_PROMPT_CHAR_LIMIT -> 1-Step.
        - exactly 1 external_system_marker -> 1-Step.

        LLM path: BrainManager.generate(decomposition_prompt) -> JSON ->
        Pydantic-Validate -> MissionPlan. On parse failure: fallback to
        1-Step-Plan, no crash.
        """
        if not mission_prompt or not mission_prompt.strip():
            raise ValueError("MissionDecomposer: empty prompt")

        # A single step qualifies for a LEAN workspace only with positive
        # standalone evidence and no source affinity. Ambiguous prompts keep
        # the full worktree (needs_repo=True) — conservative by design.
        lean_eligible = _workspace_requirement(mission_prompt) is False

        # Heuristic 1: short prompts are never multi-step
        if len(mission_prompt) < SHORT_PROMPT_CHAR_LIMIT:
            return self._single_step_plan(
                mission_prompt, reason="short_prompt", needs_repo=not lean_eligible
            )

        # Heuristic 2: exactly one external-system marker is sufficient for 1 step
        marker_count = self._count_external_markers(mission_prompt)
        if marker_count <= 1:
            return self._single_step_plan(
                mission_prompt,
                reason="single_external_target",
                needs_repo=not lean_eligible,
            )

        # LLM path — Brain not bound -> fallback single-step.
        if self._brain is None:
            logger.info(
                "MissionDecomposer: brain=None, falling back to single-step plan"
            )
            return self._single_step_plan(
                mission_prompt,
                reason="no_brain_available",
                needs_repo=not lean_eligible,
            )

        # LLM decomposition
        decomposition_prompt = self._build_decomposition_prompt(mission_prompt)
        try:
            raw = await self._brain(decomposition_prompt)
        except Exception:  # noqa: BLE001
            logger.warning(
                "MissionDecomposer: brain call raised — fallback single-step",
                exc_info=True,
            )
            return self._single_step_plan(
                mission_prompt,
                reason="brain_error",
                needs_repo=not lean_eligible,
            )

        plan = self._parse_plan(raw, mission_prompt)
        if plan is None:
            logger.info("MissionDecomposer: parse failed, falling back to single-step")
            return self._single_step_plan(
                mission_prompt,
                reason="parse_failed",
                needs_repo=not lean_eligible,
            )

        return plan

    # --- Internals ---

    def _single_step_plan(
        self, mission_prompt: str, *, reason: str, needs_repo: bool = True
    ) -> MissionPlan:
        """Fallback: entire mission as a single step.

        ``needs_repo`` defaults to True for callers that have not classified a
        prompt. All built-in paths pass the deterministic repo-affinity result,
        including no-brain/error/parse fallbacks. This matters in copied or
        frozen installations: a repository-independent fallback remains
        runnable in a lean workspace even though no source checkout exists.
        """
        slug = _slugify(mission_prompt)[:40] or "task"
        return MissionPlan(
            steps=[
                Step(
                    slug=slug,
                    prompt=mission_prompt,
                    worker_cli="claude",
                    model="",  # let the worker pick its configured primary
                    needs_repo=needs_repo,
                )
            ],
            n_workers=1,
            expected_output=f"Single-step plan ({reason})",
        )

    @staticmethod
    def _count_external_markers(prompt: str) -> int:
        """Counts unique external-system markers in the prompt."""
        lower = prompt.lower()
        return sum(1 for m in EXTERNAL_SYSTEM_MARKERS if m.lower() in lower)

    @staticmethod
    def _build_decomposition_prompt(mission_prompt: str) -> str:
        """Decomposer prompt for the LLM."""
        return (
            f"Split this mission into 1 to {MAX_STEPS} tasks only when each task has "
            "a clear purpose and can be completed independently or after explicit "
            "dependencies. The runtime may execute fewer tasks concurrently. Each "
            "step prompt must stand alone. Mark approval_risk as routine, sensitive, "
            "or external for planning visibility only; this label never grants tool "
            "permission.\n\n"
            f"Mission:\n<<<{mission_prompt}>>>\n\n"
            "Reply with only this JSON:\n"
            '{"steps": [{"slug": "kebab-case", "prompt": "<complete instructions>", '
            '"purpose": "<task purpose>", "expected_deliverable": "<verifiable output>", '
            '"approval_risk": "routine|sensitive|external", "dependencies": [], '
            '"capability_requirements": ["exact broker tool names required"], '
            '"needs_repo": true | false}], '
            f'"n_workers": <1..{MAX_STEPS}>, '
            '"expected_output": "<one sentence>"}\n'
            "needs_repo is true only when the step reads or changes the Dodaios "
            "source checkout. Missing purpose and deliverable fields from older "
            "planner outputs are filled from the task prompt and expected output."
        )

    def _parse_plan(self, raw: str, mission_prompt: str) -> MissionPlan | None:
        """Attempts to validate the LLM output as a MissionPlan."""
        json_blob = _extract_json_object(raw)
        if json_blob is None:
            return None
        try:
            data: Any = json.loads(json_blob)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None

        # n_workers default = len(steps) when not provided
        if "n_workers" not in data and "steps" in data:
            data["n_workers"] = len(data["steps"])

        # Older model outputs predate ``needs_repo`` and therefore omit it.
        # Backfill those outputs from deterministic source-affinity rather than
        # allowing Step's persistence-safe default (True) to disable every
        # standalone mission in a copied/container distribution. Conversely,
        # an explicit model-provided False may never override clear source
        # affinity in either the original mission or the individual step.
        mission_requirement = _workspace_requirement(mission_prompt)
        raw_steps = data.get("steps")
        if isinstance(raw_steps, list):
            for raw_step in raw_steps:
                if not isinstance(raw_step, dict):
                    continue
                step_prompt = raw_step.get("prompt")
                if isinstance(step_prompt, str):
                    raw_step.setdefault("purpose", raw_step.get("slug") or "Complete assigned task")
                    raw_step.setdefault(
                        "expected_deliverable",
                        data.get("expected_output") or step_prompt[:500],
                    )
                raw_step.setdefault("approval_risk", "routine")
                step_prompt = raw_step.get("prompt")
                step_requirement = (
                    _workspace_requirement(step_prompt)
                    if isinstance(step_prompt, str)
                    else None
                )
                inferred = (
                    step_requirement
                    if step_requirement is not None
                    else mission_requirement
                )
                if inferred is not None:
                    # Deterministic evidence owns the boundary: a model cannot
                    # downgrade source work or unnecessarily disable a clearly
                    # remote/standalone task in a source-less installation.
                    raw_step["needs_repo"] = inferred
                elif "needs_repo" not in raw_step:
                    # Neither the step nor mission is classifiable. Preserve
                    # the fail-closed persistence default.
                    raw_step["needs_repo"] = True

        try:
            return MissionPlan.model_validate(data)
        except ValidationError as exc:
            logger.debug("MissionDecomposer: ValidationError: %s", exc)
            return None


# --- Module-level helpers ---


_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(text: str) -> str:
    """ASCII kebab slug from arbitrary text — for worktree naming."""
    lowered = text.lower().strip()
    slug = _SLUG_RE.sub("-", lowered).strip("-")
    return slug


_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json_object(raw: str) -> str | None:
    """Extracts the first {…} block from the LLM output (including nested)."""
    match = _JSON_OBJECT_RE.search(raw)
    if match is None:
        return None
    return match.group(0)


__all__ = [
    "EXTERNAL_SYSTEM_MARKERS",
    "MAX_STEPS",
    "SHORT_PROMPT_CHAR_LIMIT",
    "BrainCallerFn",
    "MissionDecomposer",
    "MissionPlan",
    "Step",
]
