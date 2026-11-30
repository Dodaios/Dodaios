"""The model that writes prompts for the panes."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from dodaios.ui.web import agentic_ide_routes as _r

router = APIRouter()


def _safe_int(value: object, default: int) -> int:
    try:
        n = int(str(value))
        return n if n > 0 else default
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# Who writes the task briefs                                                   #
# --------------------------------------------------------------------------- #
# Composing a brief is the one Agentic IDE step that bills a per-token API key,
# and most users running coding agents already pay for a subscription that can
# do the same work. This lets them spend that instead — and, for a downloader
# whose ONLY credential is a coding subscription, it is the difference between a
# written brief and the deterministic regex one on every single instruction.


class PromptWriterOption(BaseModel):
    id: str = Field(description="Value to send back to PUT /prompt-writer.")
    label: str = Field(description="Human-readable name for the picker.")
    connected: bool = Field(
        description=(
            "Whether this option can actually write right now. False on a "
            "subscription whose CLI is not signed in on this machine — the "
            "usual reason a plan sits unused while an API key is billed."
        )
    )


class PromptWriterState(BaseModel):
    prompt_writer: str = Field(description="The currently configured choice.")
    options: list[PromptWriterOption] = Field(
        description="Every value this install accepts, with its live state."
    )


class PromptWriterRequest(BaseModel):
    prompt_writer: str = Field(
        description=(
            "'auto', 'subscription', 'api', or a specific brain provider id from the options list."
        )
    )


def _writer_candidates() -> list[tuple[str, bool]]:
    """The subscription providers this install knows, with their live state.

    Separated from the routes so the tests can pin a candidate set without a
    signed-in CLI on the test machine — and so a failure to probe degrades to an
    empty list rather than a 500 on a settings page.
    """
    try:
        from dodaios.brain import resolver
        from dodaios.core.config import load_config

        config = load_config()
        return [
            (provider, resolver._subscription_connected(provider))
            for provider in resolver._subscription_candidates(config)
        ]
    except Exception:  # noqa: BLE001 - a settings page must still render
        _r.log.info("prompt-writer: candidate probe failed", exc_info=True)
        return []


def _persist_prompt_writer(value: str) -> None:
    """Write the choice to jarvis.toml through the atomic writer (AP-7)."""
    from dodaios.core.config_writer import set_agentic_ide_prompt_writer

    set_agentic_ide_prompt_writer(value)


def _current_prompt_writer() -> str:
    try:
        from dodaios.core.config import load_config

        return str(load_config().agentic_ide.prompt_writer or "auto")
    except Exception:  # noqa: BLE001 - report the default rather than failing
        return "auto"


def _provider_label(provider: str) -> str:
    """A provider's own display name, falling back to its id.

    The picker must name the CLI the user actually connected. Reading it from
    the provider card rather than mapping ids here is what keeps that true for
    a CLI this file has never heard of (AP-21).
    """
    try:
        from ..provider_spec import get_spec

        spec = get_spec(provider)
        return str(getattr(spec, "label", "") or provider) if spec else provider
    except Exception:  # noqa: BLE001 - a label is decoration, the id is the value
        return provider


def _tool_model_option() -> PromptWriterOption:
    """The "use the model I already picked" option, named so it is recognisable.

    The label carries the actual selection because that is the whole question
    the user is answering. "Tool Model" alone tells someone nothing about which
    model would write their briefs; "Tool Model (Gemini)" does, and an install
    with nothing pinned says so instead of offering a choice that cannot run.
    """
    try:
        from dodaios.brain.resolver import _tool_model_selection
        from dodaios.core.config import load_config

        provider, model = _tool_model_selection(load_config())
    except Exception:  # noqa: BLE001 - a settings page must still render
        _r.log.info("prompt-writer: tool-model probe failed", exc_info=True)
        provider, model = "auto", None

    if provider == "auto":
        return _r.PromptWriterOption(
            id="tool_model",
            label="Tool Model (none selected yet)",
            connected=False,
        )
    # Plain ASCII separator: this label is rendered in the desktop UI but also
    # printed by `jarvis api agentic-ide prompt-writer`, and a terminal's
    # encoding is not ours to assume (Windows defaults to cp1252).
    detail = f"{_r._provider_label(provider)}"
    if model:
        detail = f"{detail} - {model}"
    return _r.PromptWriterOption(
        id="tool_model",
        label=f"Tool Model ({detail})",
        connected=_r._tool_model_usable(provider),
    )


def _tool_model_usable(provider: str) -> bool:
    """Whether the pinned Tool Model could write right now.

    Checked without instantiating anything: a settings page asks this on every
    render, and the two things that actually block it — the provider not being
    in this build, and its credential being absent — are both cheap to read.
    """
    try:
        from dodaios.brain.app_control import is_credential_present
        from dodaios.brain.provider_registry import BrainProviderRegistry

        from ..provider_spec import get_spec

        spec = get_spec(provider)
        if spec is None or provider not in set(BrainProviderRegistry().available()):
            return False
        return bool(is_credential_present(spec))
    except Exception:  # noqa: BLE001 - unknown means "do not promise it works"
        _r.log.info("prompt-writer: tool-model usability probe failed", exc_info=True)
        return False


def _writer_options() -> list[PromptWriterOption]:
    candidates = _r._writer_candidates()
    options = [
        _r.PromptWriterOption(
            id="auto",
            label="Automatic (your Tool Model, else the API model, else a connected subscription)",
            connected=True,
        ),
        _r._tool_model_option(),
        _r.PromptWriterOption(
            id="subscription",
            label="Any connected coding CLI (never an API key)",
            connected=any(connected for _id, connected in candidates),
        ),
        _r.PromptWriterOption(
            id="api",
            label="API model (billed per token)",
            connected=True,
        ),
    ]
    for provider, connected in candidates:
        options.append(
            _r.PromptWriterOption(
                id=provider, label=_r._provider_label(provider), connected=connected
            )
        )
    return options


@router.get(
    "/prompt-writer",
    response_model=PromptWriterState,
    summary="Who writes Agentic-IDE task briefs",
)
def prompt_writer_state() -> PromptWriterState:
    """Report the configured brief writer and every option, with live state."""
    return _r.PromptWriterState(
        prompt_writer=_r._current_prompt_writer(), options=_r._writer_options()
    )


@router.put(
    "/prompt-writer",
    response_model=PromptWriterState,
    summary="Choose who writes Agentic-IDE task briefs",
)
def set_prompt_writer(payload: PromptWriterRequest) -> PromptWriterState:
    """Persist the brief writer.

    Refuses a provider this install does not offer, and refuses one whose CLI is
    not signed in: pinning either would leave every instruction falling back to
    the deterministic prompt while the UI claimed the subscription was chosen.
    The moment of choosing is the moment the user can still fix it.
    """
    requested = (payload.prompt_writer or "").strip()
    options = _r._writer_options()
    match = next((option for option in options if option.id == requested), None)
    if match is None:
        raise _r.HTTPException(
            status_code=422,
            detail=(
                f"Unknown prompt writer '{requested}'. Pick one of: "
                + ", ".join(option.id for option in options)
            ),
        )
    if not match.connected:
        # Name the actual blocker. "Not signed in" is true of a coding CLI and
        # nonsense about a Tool Model, and a user sent to fix the wrong thing
        # gives up on the setting rather than on the diagnosis.
        detail = (
            "No usable Tool Model is configured. Pick one in the Tool Model "
            "settings — with its API key entered — then choose it here."
            if requested == "tool_model"
            else f"'{match.label}' is not signed in on this machine. Connect it "
            "first, or choose 'auto'."
        )
        raise _r.HTTPException(status_code=409, detail=detail)
    _r._persist_prompt_writer(requested)
    # The composer answers "who writes" from a short-lived cache; a user who
    # just changed the answer must not have the next brief written by the old
    # one for the rest of the TTL.
    from dodaios.agentic_ide.writer import invalidate_writer_cache

    invalidate_writer_cache()
    return _r.PromptWriterState(prompt_writer=requested, options=_r._writer_options())
