"""Request and response models of the Agentic-IDE routes."""

from __future__ import annotations

from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

from dodaios.agentic_ide import recap_engine
from dodaios.agentic_ide.session import MAX_PANES_PER_REQUEST, MAX_PROMPT_CHARS, MAX_TERMINAL_NAME
from dodaios.core.workspace_view import WORKSPACE_VIEWS
from dodaios.ui.web.agentic_ide_routes.common import (
    _ACCOUNT_FIELD_DESCRIPTION,
    DROP_DETAIL_MAX_CHARS,
    MAX_PROMPT_ATTACHMENTS,
)


class TerminalRequest(BaseModel):
    agent: str = Field(description="Coding agent to run: 'claude' or 'codex'.")
    name: str | None = Field(
        default=None,
        description="Call-sign for this terminal; auto-assigned when omitted.",
    )
    account: str | None = Field(default=None, description=_ACCOUNT_FIELD_DESCRIPTION)
    model: str | None = Field(
        default=None,
        description=(
            "Model to run this pane on, from the entry's own list in "
            "GET /agents. Omitted (or a model this CLI does not offer) opens "
            "the pane on the CLI's own default."
        ),
    )
    effort: str | None = Field(
        default=None,
        description=(
            "Reasoning effort for this pane, from the entry's ladder in "
            "GET /agents. Omitted leaves it to the CLI."
        ),
    )
    permission_mode: str | None = Field(
        default=None,
        description=(
            "How often the agent asks before it acts, from the entry's ladder "
            "in GET /agents. Omitted opens the pane in the CLI's own stance."
        ),
    )


class StartSessionRequest(BaseModel):
    folder: str = Field(description="Absolute path of the folder to work in.")
    project_id: str | None = Field(
        default=None, description="Owning project from the project library."
    )
    name: str | None = Field(default=None, max_length=120, description="Optional workspace name.")
    terminals: list[TerminalRequest] = Field(
        default_factory=list,
        description="One entry per terminal, in grid order.",
    )
    computer_id: str | None = Field(
        default=None,
        description=(
            "Run every terminal on this connected computer (Computers) instead of "
            "this machine; the server is checked and the folder is copied there "
            "first. The CLIs need to be installed there, not here."
        ),
    )


class PlaceRequest(BaseModel):
    workspace_id: str | None = Field(default=None, description="Workspace the pane is in.")
    computer_id: str | None = Field(
        default=None,
        description="Connected computer to run on; null brings the work back to this machine.",
    )


class ForkTerminalRequest(BaseModel):
    workspace_id: str | None = Field(default=None, description="Workspace the pane is in.")
    worktree: bool = Field(
        default=False,
        description=(
            "False copies the chat into a new pane in the same folder; true first "
            "creates a git worktree on a new branch and runs the copy there."
        ),
    )
    name: str | None = Field(
        default=None,
        description="Branch and worktree name (worktree forks only); suggested when omitted.",
    )
    direction: str = Field(default="right", description="Where the fork opens beside the pane.")


class AddTerminalRequest(BaseModel):
    workspace_id: str | None = Field(default=None, description="Workspace to add the session to.")
    agent: str | None = Field(
        default=None,
        description="Coding agent to run; defaults to the anchor terminal's.",
    )
    name: str | None = Field(
        default=None,
        description="Call-sign for the new terminal; auto-assigned when omitted.",
    )
    anchor: str | None = Field(
        default=None,
        description="Call-sign of the terminal to split; defaults to the last one.",
    )
    computer_id: str | None = Field(
        default=None,
        description=(
            "Where the new terminal runs: a connected computer's id, or null for "
            "this machine. Omitted, it runs where its anchor runs (or where the "
            "whole workspace runs); a computer gets the folder copied first."
        ),
    )
    direction: str = Field(
        default="right",
        description=(
            "'right' opens a new pane beside the anchor, 'down' splits the "
            "anchor's own column under it, 'left' places it to the left, and "
            "'up' / 'above' places it above the anchor."
        ),
    )
    account: str | None = Field(
        default=None,
        description=(
            "Which stored subscription to run on; defaults to the anchor pane's, "
            "then to the active account."
        ),
    )
    model: str | None = Field(
        default=None,
        description=(
            "Model to run this pane on, from the entry's own list in "
            "GET /agents. Omitted (or a model this CLI does not offer) opens "
            "the pane on the CLI's own default."
        ),
    )
    effort: str | None = Field(
        default=None,
        description=(
            "Reasoning effort for this pane, from the entry's ladder in "
            "GET /agents. Omitted leaves it to the CLI."
        ),
    )
    permission_mode: str | None = Field(
        default=None,
        description=(
            "How often the agent asks before it acts, from the entry's ladder "
            "in GET /agents. Omitted opens the pane in the CLI's own stance."
        ),
    )


class AddTerminalsRequest(BaseModel):
    """Open several panes at once (the spoken "five more terminals")."""

    count: int = Field(
        default=1,
        ge=1,
        le=MAX_PANES_PER_REQUEST,
        description="How many terminals to open in this one request.",
    )
    agent: str | None = Field(
        default=None,
        description="Coding agent to run in all of them; defaults to the last pane's.",
    )
    account: str | None = Field(default=None, description=_ACCOUNT_FIELD_DESCRIPTION)
    workspace_id: str | None = Field(default=None, description="Workspace to add the sessions to.")


class MoveTerminalRequest(BaseModel):
    """Where an existing pane should be drawn from now on."""

    target: str = Field(
        min_length=1,
        description="Call-sign of the pane it was dropped on, e.g. 'Mika'.",
    )
    position: str = Field(
        default="swap",
        description=(
            "'swap' exchanges the two panes and keeps the workspace's shape; "
            "'left'/'right'/'above'/'below' put the moved pane on that side "
            "OF THE TARGET, splitting the target's own rectangle in half."
        ),
    )


class TransferTerminalRequest(BaseModel):
    """Which open workspace a pane should belong to from now on."""

    workspace_id: str | None = Field(
        default=None,
        description="Workspace the pane is in now; defaults to the workspace on screen.",
    )
    target_workspace_id: str = Field(
        min_length=1,
        description="Open workspace to move the pane into.",
    )
    anchor: str | None = Field(
        default=None,
        description=(
            "A pane of the target workspace to put the moved one beside "
            "(call-sign or 'pane:<history_id>'). Omitted, it joins the edge."
        ),
    )
    side: Literal["left", "right", "above", "below"] = Field(
        default="right",
        description="Which side of the anchor pane it goes on; ignored without one.",
    )


class RefoldRequest(BaseModel):
    """How deep the workspace's columns should be from now on."""

    depth: int = Field(
        ge=1,
        description=(
            "Panes stacked per column. 1 is the single row a workspace opens "
            "in; 2 folds it into two rows, which is what a row too narrow for "
            "the agents' own interface needs."
        ),
    )


class LayoutWeightsRequest(BaseModel):
    """The workspace tree as the dragging client saw it, weights included."""

    layout: dict = Field(
        description=(
            "The whole split tree in its wire form (the session state's "
            "'layout' field), carrying the dragged weights. Only the weights "
            "are adopted; the structure stays the server's."
        ),
    )


class CloseTerminalsRequest(BaseModel):
    """The terminal panes one destructive batch action should stop."""

    names: list[str] = Field(
        min_length=1,
        description="Call-signs of the terminals to close.",
    )


class ModeRequest(BaseModel):
    enabled: bool = Field(
        description="True narrows Dodaios to this workspace; False returns to normal."
    )


#: Layer 3 of the workspace-view enum (``docs/anti-drift-three-layer.md``).
#: Pydantic cannot take a tuple in ``Literal[...]``, so the values are spelled
#: again here and the assertion below makes that duplication safe: any drift
#: from layer 0 fails at import, which means pytest collection fails, rather
#: than producing an HTTP 422 for one specific body weeks later.
WorkspaceViewName = Literal["grid", "chat"]
if set(get_args(WorkspaceViewName)) != set(WORKSPACE_VIEWS):  # pragma: no cover - guard
    raise RuntimeError(
        "WorkspaceViewName drifted from WORKSPACE_VIEWS — update both "
        "(dodaios/core/workspace_view.py is the source of truth)."
    )


class SurfaceContextRequest(BaseModel):
    """Which terminal the Agentic-IDE UI shows and targets for prompts."""

    workspace_id: str = Field(description="Workspace currently rendered by this view.")
    view: WorkspaceViewName | None = Field(
        default=None,
        description="Which reading mode is on screen: grid or chat.",
    )
    chat_view: bool | None = Field(
        default=None,
        description=(
            "Deprecated — superseded by `view`. Still read so a desktop WebView "
            "still holding an older bundle keeps reporting its surface "
            "correctly for the seconds before it reloads itself."
        ),
    )
    on_screen: bool = Field(description="Whether the Agentic-IDE section is visible.")
    terminal: str | None = Field(
        default=None,
        description="Visible pane call-sign; null when no single pane is shown.",
    )
    prompt_target: str | None = Field(
        default=None,
        description=(
            "Pane selected by the prompt bar and voice orb; null when no pane "
            "can accept an instruction."
        ),
    )


class TerminalTextSizeRequest(BaseModel):
    """How large the text in the workspace's terminals should be, in pixels."""

    terminal_font_size: int = Field(
        description=(
            "Terminal text size in pixels. Values outside the supported range "
            "are clamped to the nearest usable one rather than rejected; the "
            "response says what was actually stored."
        )
    )


class LaunchPresetAgent(BaseModel):
    """One agent in a saved lineup and how many sessions of it to start."""

    agent: str = Field(description="Coding agent id, e.g. 'claude', 'codex', 'kimi'.")
    count: int = Field(ge=1, le=MAX_PANES_PER_REQUEST, description="Sessions of this agent.")


class LaunchPreset(BaseModel):
    """A named lineup for the New-workspace dialog."""

    id: str = Field(default="", description="Stable id; empty for a new preset.")
    name: str = Field(min_length=1, max_length=40, description="Name shown on the preset card.")
    agents: list[LaunchPresetAgent] = Field(min_length=1, description="Agents in launch order.")


class LaunchPresetsRequest(BaseModel):
    """The complete list of saved lineups, replacing the stored one."""

    presets: list[LaunchPreset] = Field(max_length=24, description="Presets in display order.")


class ActiveAccountRequest(BaseModel):
    """Which subscription new terminals of one coding CLI should open on."""

    agent: str = Field(description="Coding agent to switch: 'claude' or 'codex'.")
    account_id: str = Field(
        description=(
            "Id of a stored subscription of that agent (see /api/agent-accounts). "
            "Terminals that are already open keep the account they started with."
        )
    )


class SwitchSeatRequest(BaseModel):
    """Which subscription a coding CLI and all of its running agents move to."""

    agent: str = Field(
        description=(
            "Coding CLI to switch. GET /api/agent-accounts for the CLIs this build can switch."
        )
    )
    account_id: str = Field(description="Id of a stored subscription of that agent.")


class ModelFallbackRequest(BaseModel):
    """Whether a coding thread moves on to another model when its model is limited."""

    enabled: bool = Field(
        description="Switch a limited thread to the next model of its CLI's chain and go on.",
    )


class ProviderFailoverRequest(BaseModel):
    """Cross-provider automatic failover settings for Agentic IDE coding threads."""

    enabled: bool | None = Field(
        default=None,
        description=(
            "Automatically switch between signed-in subscription providers via context handover."
        ),
    )
    order: list[str] | None = Field(
        default=None,
        description="Preferred failover order of platforms or runners.",
    )
    thresholds: dict[str, float] | None = Field(
        default=None,
        description="Per-platform usage thresholds in percent (50-100).",
    )
    weekly_thresholds: dict[str, float] | None = Field(
        default=None,
        description="Optional per-platform 7-day weekly usage thresholds in percent (50-100).",
    )
    return_policy: str | None = Field(
        default=None,
        description="Either 'stay' or 'return_on_reset'.",
    )
    wait_if_reset_under_s: int | None = Field(
        default=None,
        ge=0,
        le=1800,
        description="Wait natively if quota resets within this many seconds (0 disables).",
    )


class AutoSwitchRequest(BaseModel):
    """When running work moves off a subscription that is running out."""

    enabled: bool | None = Field(
        default=None,
        description="Move work to the next subscription automatically. Omit to keep.",
    )
    at_percent: float | None = Field(
        default=None,
        ge=50,
        le=100,
        description=(
            "Spent share of a plan limit at which its work moves on, e.g. 97 "
            "for three percent left. A refused request always moves the work. "
            "Omit to keep."
        ),
    )


class ActivateWorkspaceRequest(BaseModel):
    """Which workspace should be on screen."""

    id: str | None = Field(
        default=None,
        description=(
            "Workspace to bring to the front. Null means no workspace is shown "
            "— what the UI is in while the wizard opens an additional one. "
            "Nothing is closed either way."
        ),
    )


class RenameWorkspaceRequest(BaseModel):
    """A new label for one workspace tab."""

    name: str = Field(
        min_length=1,
        max_length=80,
        description="New workspace tab name; the folder itself is unchanged.",
    )


class RenameTerminalRequest(BaseModel):
    """A new call-sign for one pane."""

    name: str = Field(
        min_length=1,
        max_length=MAX_TERMINAL_NAME,
        description=(
            "New call-sign for the pane. The agent running in it is not touched — "
            "only the name it is addressed by changes."
        ),
    )


class ArchiveTerminalRequest(BaseModel):
    """Hide or restore one pane in the chat-mode session list."""

    archived: bool
    #: Pins the search to one tab. Every workspace numbers its panes from T1,
    #: so without this the front workspace would archive the wrong pane
    #: whenever two tabs are open. The session list always knows which tab a
    #: row came from.
    workspace_id: str | None = None


class WorkspaceCard(BaseModel):
    """One open workspace, as the workspace bar shows it."""

    id: str
    project_id: str = ""
    folder: str
    name: str
    branch: str | None = None
    terminals: int
    live_terminals: int = Field(
        description="Panes whose agent is running right now, not just placed."
    )
    focus_mode: bool
    created_at: float
    last_active_at: float
    active: bool


class WorkspacesResponse(BaseModel):
    workspaces: list[WorkspaceCard]
    active_id: str | None = None
    max_workspaces: int | None


class TerminalOrderRequest(BaseModel):
    terminal_ids: list[str] = Field(
        description="Every terminal history_id exactly once, in row-major grid order.",
    )


class WorkspaceOrderRequest(BaseModel):
    workspace_ids: list[str] = Field(
        description="Every open workspace id exactly once, in left-to-right tab order.",
    )


class SpawnGroupRequest(BaseModel):
    """One "N panes running agent X" part of a fleet request."""

    count: int = Field(
        ge=1,
        le=MAX_PANES_PER_REQUEST,
        description="How many terminals to open in this group.",
    )
    agent: str | None = Field(
        default=None,
        description="Coding agent for this group; defaults to the last pane's.",
    )
    account: str | None = Field(default=None, description=_ACCOUNT_FIELD_DESCRIPTION)


class FanOutRequest(BaseModel):
    """Run ONE task across several coding agents at once."""

    instruction: str = Field(
        min_length=1,
        max_length=MAX_PROMPT_CHARS,
        description="What the fleet should do, in plain words.",
    )
    terminals: list[str] = Field(
        default_factory=list,
        description=(
            "Call-signs of existing terminals to brief. Combine with 'spawn' "
            "or leave empty to brief only the newly opened panes."
        ),
    )
    spawn: list[SpawnGroupRequest] = Field(
        default_factory=list,
        description=(
            "Panes to open before briefing, group by group — this is how a "
            "mixed fleet (five Codex plus three Claude Code) is requested. "
            "Only the newly opened panes are briefed, so agents already "
            "working on something else are not interrupted."
        ),
    )
    split: bool = Field(
        default=False,
        description=(
            "Divide the instruction into one distinct assignment per agent "
            "instead of giving all of them the same brief. Use it when the "
            "agents should cover different areas; leave it off when they "
            "should all do the same thing."
        ),
    )
    dry_run: bool = Field(
        default=False,
        description=(
            "Plan the division of labour and return it WITHOUT typing anything into any agent."
        ),
    )
    force: bool = Field(
        default=False,
        description=(
            "Spawn a second fleet even though the same instruction recently "
            "went to panes that are still open. Set it ONLY when the user "
            "explicitly asked to run the same task again — a repeated order "
            "without it is refused with the call-signs already working on it."
        ),
    )


class PromptAttachment(BaseModel):
    """One analysed file the user dropped, on its way back into a prompt.

    Returned by ``POST /terminals/{name}/attach?analyze=true`` and handed back
    here unchanged. It travels through the caller rather than being held on the
    server because a drop and the sentence that explains it are one user action
    split across two requests: parking the analysis server-side would make two
    browser tabs, the CLI and a voice turn fight over whose attachment is
    "current".
    """

    name: str = Field(description="The dropped file's display name.")
    reference: str = Field(
        default="",
        description="How the agent should refer to the file (@path or a quoted path).",
    )
    kind: str = Field(
        default="other",
        description="What the file is: image, text, pdf, or other.",
    )
    detail: str = Field(
        default="",
        max_length=DROP_DETAIL_MAX_CHARS,
        description=(
            "The vision description of an image, or the extracted text of a "
            "document. Empty when neither could be produced."
        ),
    )
    described_by: str = Field(
        default="none",
        description="Which layer produced 'detail': vision, extraction, or none.",
    )
    note: str = Field(
        default="",
        description="Why 'detail' is empty or shortened. Empty on the happy path.",
    )


class PicksRequest(BaseModel):
    """What a running pane should run on from now — any subset of the three."""

    model: str | None = Field(default=None, max_length=120)
    effort: str | None = Field(default=None, max_length=32)
    permission_mode: str | None = Field(default=None, max_length=32)


class PromptRequest(BaseModel):
    prompt: str = Field(
        max_length=MAX_PROMPT_CHARS,
        description="Text to type into the terminal, followed by Enter.",
    )
    compose: bool = Field(
        default=False,
        description=(
            "Rewrite the text into a briefed prompt for the coding agent and "
            "attach @file references from this workspace before sending. Meant "
            "for spoken/rough instructions; the typed prompt bar sends as-is."
        ),
    )
    dry_run: bool = Field(
        default=False,
        description="Compose and return the prompt WITHOUT sending it.",
    )
    attachments: list[PromptAttachment] = Field(
        default_factory=list,
        max_length=MAX_PROMPT_ATTACHMENTS,
        description=(
            "Files the user dropped with this instruction, as returned by the "
            "attach endpoint with analyze=true. Their descriptions and extracted "
            "text are folded into the composed prompt so the coding agent gets "
            "the content of a screenshot it may not be able to open itself."
        ),
    )


class AgentStatus(BaseModel):
    name: str
    display_name: str
    installed: bool
    version: str | None = None
    install_command: str | None = None
    kind: str = Field(
        default="cli",
        description=(
            "'cli' for a coding agent, 'shell' for a plain terminal. A client uses "
            "this to say what a pane will be, without hardcoding entry names."
        ),
    )
    description: str = Field(default="", description="One line for a picker.")
    custom: bool = Field(
        default=False,
        description=(
            "True for a CLI the user added themselves. A surface uses this to "
            "offer editing or removing it, which makes no sense for a shipped "
            "entry."
        ),
    )
    logo_url: str = Field(
        default="",
        description=(
            "Where to fetch this entry's mark. Empty for a shipped entry, whose "
            "logo is a local asset the client already has, and for a custom one "
            "with no logo, which falls back to a monogram."
        ),
    )
    accepts_prompts: bool = Field(
        default=True,
        description=(
            "Can Dodaios type a message into a pane of this entry at all? False "
            "for an entry whose own interface is somewhere else (DeepSeek "
            "Harness boots a server and puts its chat in the browser), which a "
            "surface that opens a CHAT has to know before it offers the entry."
        ),
    )
    # --- What a pane of this entry can be OPENED on -------------------------
    #
    # Deliberately the agent chat's own catalog shape (``AgentChatProvider`` in
    # the frontend): the IDE's chat surface draws its picks with the front
    # page's composer, so an entry answering in the shape that composer already
    # reads is what keeps one model picker in the app instead of two. Empty
    # lists are an honest "this CLI takes no such pick", and the picker then
    # shows nothing to choose rather than a control that does nothing.
    models: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "Models a new pane of this entry may run on, curated or read live "
            "from the CLI itself. Empty when the CLI publishes no list — the "
            "pane then opens on whatever it defaults to."
        ),
    )
    default_model: str = Field(
        default="",
        description=(
            "The model a pane opens on when nobody picks one; empty means the "
            "CLI's own default, which is what every entry currently answers."
        ),
    )
    effort_levels: list[str] = Field(
        default_factory=list,
        description="Reasoning-effort ladder, ascending. Empty = no effort pick.",
    )
    default_effort: str = Field(
        default="", description="The level a pane opens on when nobody picks one."
    )
    permission_modes: list[dict[str, str]] = Field(
        default_factory=list,
        description=(
            "How often the agent asks before it acts: id, label and one "
            "sentence each. Only the stances this CLI can be LAUNCHED into."
        ),
    )
    default_permission_mode: str = Field(
        default="",
        description="The stance a pane opens in; empty means the CLI's own default.",
    )


class AgentsResponse(BaseModel):
    terminal_available: bool
    #: The most panes one launch or batch request opens. A guard on a single
    #: request, never a limit on how many a workspace holds.
    max_panes_per_request: int
    suggested_names: list[str]
    agents: list[AgentStatus]


class FolderItem(BaseModel):
    name: str
    path: str
    is_project: bool
    is_repo: bool


class FoldersResponse(BaseModel):
    path: str | None
    parent: str | None
    entries: list[FolderItem]
    error: str | None = None
    # Human-facing name of this machine ("Ruben's MacBook"), so the picker can
    # label the start points with the device rather than the account folder
    # ("Administrator" tells the user nothing about which computer this is).
    device_name: str | None = None
    # The home folder: what a relative path typed on the start view is read
    # against, and what an example path in a hint is built from.
    home: str | None = None
    # The folder holds more sub-folders than one listing carries.
    truncated: bool = False


class WorkspaceFileItem(BaseModel):
    """One workspace-relative entry in the IDE file explorer."""

    name: str
    path: str = Field(description="POSIX-style path relative to the workspace root.")
    is_directory: bool
    is_symlink: bool = False
    size: int | None = None


class WorkspaceFilesResponse(BaseModel):
    workspace_id: str
    root_name: str
    path: str
    entries: list[WorkspaceFileItem]
    truncated: bool = False
    error: str | None = None


class ChangeAuthorItem(BaseModel):
    """A pane whose coding agent wrote a changed file, by its own record."""

    pane: str = Field(description="The pane's call-sign, e.g. 'T3'.")
    history_id: str
    agent: str
    display_name: str
    last_edit_ms: int = Field(default=0, description="When it last wrote the file; 0 if unknown.")


class ChangedFileItem(BaseModel):
    """One path an agent changed, relative to the workspace root."""

    path: str
    status: str = Field(description="'modified', 'added', 'deleted', 'untracked' or 'conflicted'.")
    added: int | None = Field(default=None, description="Lines added; null when unknown.")
    removed: int | None = Field(default=None, description="Lines removed; null when unknown.")
    is_directory: bool = False
    authors: list[ChangeAuthorItem] = Field(
        default_factory=list,
        description="Panes whose agent wrote this file, newest first; empty when unknown.",
    )


class WorkspaceChangesResponse(BaseModel):
    """What git reports as changed under the workspace folder."""

    workspace_id: str
    available: bool = Field(description="False when git or the repository is not usable.")
    branch: str = ""
    files: list[ChangedFileItem] = Field(default_factory=list)
    truncated: bool = False
    reason: str = ""


class DiffLineItem(BaseModel):
    kind: str = Field(description="'add', 'del' or 'ctx'.")
    text: str
    old_no: int | None = None
    new_no: int | None = None


class DiffHunkItem(BaseModel):
    header: str
    lines: list[DiffLineItem] = Field(default_factory=list)


class WorkspaceFileDiffResponse(BaseModel):
    """One file's difference from the last commit; an untracked file is all new."""

    workspace_id: str
    path: str
    status: str
    binary: bool = False
    added: int = 0
    removed: int = 0
    hunks: list[DiffHunkItem] = Field(default_factory=list)
    truncated: bool = False


class PaneFileDiffItem(BaseModel):
    """One file's diff inside a pane's review listing."""

    status: str
    binary: bool = False
    added: int = 0
    removed: int = 0
    hunks: list[DiffHunkItem] = Field(default_factory=list)
    truncated: bool = False


class PaneChangedFileItem(ChangedFileItem):
    """One file a pane's agent changed, compared with the code before its first write."""

    committed: bool = Field(
        default=False, description="True when nothing of it is left uncommitted."
    )
    diff: PaneFileDiffItem | None = Field(
        default=None, description="Its diff against the base; null when it is read on demand."
    )
    checkout: str = Field(
        default="",
        description="The worktree the agent made and changed it in; empty: the pane folder.",
    )
    base: str = Field(default="", description="The commit this file is compared with.")


class PaneChangesResponse(BaseModel):
    """What one pane's agent changed, committed or not."""

    workspace_id: str
    available: bool = Field(description="False when git or the repository is not usable.")
    branch: str = ""
    files: list[PaneChangedFileItem] = Field(default_factory=list)
    truncated: bool = False
    reason: str = ""
    base: str = Field(default="", description="The commit the files are compared with.")
    since_ms: int = Field(default=0, description="The agent's first change; 0 when unknown.")
    generated: int = Field(
        default=0, description="Generated files (build output) the agent changed, not listed."
    )


class WorkspaceFilePreviewResponse(BaseModel):
    """A bounded in-app preview without exposing an absolute host path."""

    workspace_id: str
    path: str
    name: str
    size: int
    media_type: str
    text: str | None = None
    truncated: bool = False
    hex_preview: str | None = None


class WorkspaceTextFileResponse(BaseModel):
    """One workspace file loaded byte-exact for the code editor."""

    workspace_id: str
    path: str
    text: str | None = Field(
        default=None, description="Exact file text; null when binary or too large."
    )
    version: str = Field(description="Content hash; send it back on save to detect conflicts.")
    size: int
    encoding: str = Field(description="Python codec the file is saved back in, e.g. utf-8, cp1252.")
    eol: Literal["\n", "\r\n"]
    binary: bool = False
    too_large: bool = False
    mixed_eol: bool = Field(
        default=False, description="The file mixes line endings; a save writes `eol` throughout."
    )


class SaveWorkspaceFileRequest(BaseModel):
    """Editor text to write over one workspace file."""

    path: str = Field(min_length=1, max_length=4096)
    text: str
    expected_version: str | None = Field(
        default=None,
        max_length=128,
        description="Version the editor loaded; null only when creating a new file.",
    )
    encoding: str = Field(default="utf-8", max_length=40)
    create: bool = False


class WorkspaceEntryRequest(BaseModel):
    """Create one file or folder inside a workspace."""

    path: str = Field(min_length=1, max_length=4096)
    kind: Literal["file", "directory"] = "file"


class MoveWorkspaceEntryRequest(BaseModel):
    """Rename or move one file or folder inside a workspace."""

    source: str = Field(min_length=1, max_length=4096)
    destination: str = Field(min_length=1, max_length=4096)


class EditorTabState(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    mode: Literal["edit", "diff", "rendered"] = "edit"
    preview: bool = False


class EditorTabsRequest(BaseModel):
    """The code editor's open tabs for one workspace, in order."""

    tabs: list[EditorTabState] = Field(default_factory=list, max_length=200)
    active: str | None = Field(default=None, max_length=4096)


class EditorBackupRequest(BaseModel):
    """Unsaved editor text, kept until it is saved or discarded."""

    path: str = Field(min_length=1, max_length=4096)
    text: str
    base_version: str | None = Field(default=None, max_length=128)
    encoding: str = Field(default="utf-8", max_length=40)


class ReplaceInFilesRequest(BaseModel):
    """Replace every match of a search in the given files."""

    query: str = Field(min_length=1, max_length=1000)
    replacement: str = Field(max_length=10_000)
    regex: bool = False
    case_sensitive: bool = False
    whole_word: bool = False
    paths: list[str] = Field(min_length=1, max_length=5000)


class CopyWorkspaceEntryRequest(BaseModel):
    """Copy one file or folder inside a workspace."""

    source: str = Field(min_length=1, max_length=4096)
    destination: str = Field(min_length=1, max_length=4096)
    unique: bool = Field(
        default=False, description="Pick a free 'copy' name when the destination is taken."
    )


class PythonIntelRequest(BaseModel):
    """The editor's buffer and cursor, for Python completions and lookups."""

    path: str = Field(min_length=1, max_length=4096)
    text: str = Field(max_length=5 * 1024 * 1024)
    line: int = Field(ge=1, description="1-based line of the cursor.")
    column: int = Field(ge=1, description="1-based column of the cursor.")


class DeleteWorkspaceEntryRequest(BaseModel):
    """Delete one file or folder; it goes to the system trash unless permanent."""

    path: str = Field(min_length=1, max_length=4096)
    permanent: bool = False


class RestoreWorkspaceEntryRequest(BaseModel):
    """Undo a delete: put the copy kept under ``token`` back where it was."""

    token: str = Field(min_length=1, max_length=64)


class SearchResponse(BaseModel):
    query: str
    entries: list[FolderItem]
    truncated: bool = False


class CreateFolderRequest(BaseModel):
    parent: str | None = Field(
        default=None,
        description="Folder to create it in; the home folder when omitted.",
    )
    name: str = Field(
        min_length=1,
        max_length=255,
        description="Name of the new folder — one segment, no slashes.",
    )


class CreateFolderResponse(BaseModel):
    folder: FolderItem | None = Field(
        default=None, description="The folder, whether made just now or already there."
    )
    error: str | None = Field(default=None, description="Why nothing was created.")


class RecentItem(BaseModel):
    path: str
    name: str
    terminals: int
    agents: dict[str, int]
    last_used: float
    exists: bool = True


class RecentsResponse(BaseModel):
    device_name: str
    recents: list[RecentItem]


class NativePickerSupport(BaseModel):
    available: bool = Field(
        description="Whether this machine can show the operating system's folder window."
    )
    backend: str | None = Field(
        default=None, description="Which program would draw it (powershell, osascript, zenity, …)."
    )
    reason: str | None = Field(
        default=None, description="Plain-language explanation when it is not available."
    )


class NativePickRequest(BaseModel):
    start: str | None = Field(
        default=None,
        description="Folder the window should open at; ignored when it no longer exists.",
    )


class NativePickResponse(BaseModel):
    path: str | None = Field(default=None, description="The chosen folder, if one was chosen.")
    cancelled: bool = Field(
        default=False, description="True when the user closed the window without choosing."
    )
    error: str | None = Field(default=None, description="Why no folder came back.")


class GrantOutsideFileRequest(BaseModel):
    """A file path Ctrl/Cmd-clicked in a terminal, possibly outside the workspace."""

    path: str = Field(
        min_length=1,
        max_length=4096,
        description="Printed path or file URI, optionally with a line and column suffix.",
    )
    browse_directory: bool = False


class OpenTerminalTargetRequest(BaseModel):
    """A path explicitly activated in one Agentic-IDE terminal."""

    workspace_id: str = Field(
        min_length=1,
        max_length=160,
        description="Workspace whose root relative paths are resolved against.",
    )
    target: str = Field(
        min_length=1,
        max_length=4096,
        description=(
            "Printed file/folder path or file URI, optionally followed by a line and column suffix."
        ),
    )


class ResolveRequest(BaseModel):
    path: str | None = Field(
        default=None,
        description="A full path from a drop (folder, file, or file:// URI).",
    )
    name: str | None = Field(
        default=None,
        description="Folder name only — used when the drop carried no path.",
    )


class ResolveResponse(BaseModel):
    resolved: str | None = None
    candidates: list[FolderItem] = Field(default_factory=list)
    detail: str = ""


class ResumeTerminal(BaseModel):
    """One pane of the workspace being offered back."""

    key: str
    name: str
    agent: str
    display_name: str
    column: int
    slot: int
    available: bool = Field(
        description=(
            "Can this pane be opened at all? False when its coding CLI is no "
            "longer installed on this machine."
        )
    )
    resumable: bool = Field(
        description=(
            "Does its CONVERSATION come back, or only its call-sign? False "
            "means the pane reopens empty — say so before anyone clicks."
        )
    )
    prompts_sent: int = 0


class ResumeWorkspace(BaseModel):
    """One workspace being offered back, with the panes it held."""

    session_id: str = ""
    folder: str = ""
    folder_name: str = ""
    name: str = Field(default="", description="The label the user gave this tab, if any.")
    folder_exists: bool = False
    available: bool = Field(
        description="False when the folder is gone or none of its CLIs are installed."
    )
    resumable_count: int = Field(
        default=0,
        description="How many of its panes bring their conversation back.",
    )
    saved_at: float = Field(
        default=0.0,
        description="When this workspace was last open, which is NOT the file's stamp.",
    )
    in_last_session: bool = Field(
        default=True,
        description=(
            "True when this workspace was open at the last save, so resuming reopens it. "
            "False for a folder that is only remembered from an earlier session."
        ),
    )
    terminals: list[ResumeTerminal] = Field(default_factory=list)


class ResumeOffer(BaseModel):
    """Everything that was open, re-checked against this machine as it is now.

    The counts describe what resuming will actually reopen — the LAST session,
    not every folder the store still remembers. ``workspaces`` lists both, each
    flagged with ``in_last_session``.
    """

    available: bool = Field(
        description="False when there is nothing to reopen, or nothing that could run."
    )
    saved_at: float = 0.0
    workspace_count: int = 0
    terminal_count: int = 0
    resumable_count: int = Field(
        default=0,
        description="How many panes across all workspaces continue their conversation.",
    )
    earlier_count: int = Field(
        default=0,
        description="Remembered folders from earlier sessions, which resuming does NOT reopen.",
    )
    workspaces: list[ResumeWorkspace] = Field(default_factory=list)


class PaneNotification(BaseModel):
    """One thing that happened in one pane, as the bell lists it."""

    id: str
    kind: str = Field(
        description=(
            "What happened: 'completed' (it was working and stopped), "
            "'needs_input' (a question is on its screen), 'exited' (its process "
            "is gone) or 'failed' (its agent could not be started)."
        )
    )
    workspace_id: str
    workspace: str = Field(default="", description="What that workspace tab is called.")
    pane_key: str
    pane: str = Field(default="", description="The pane's call-sign — 'T3'.")
    agent: str = Field(default="", description="The coding CLI's id.")
    display_name: str = Field(default="", description="What the user reads — 'Claude Code'.")
    title: str = Field(
        default="",
        description=(
            "One clause saying what happened. 'Finished' means the pane went "
            "quiet, never that the work is correct — nothing here reads the "
            "agent's output to judge its result."
        ),
    )
    detail: str = Field(default="", description="What the pane was last asked to do.")
    created_at: float
    read: bool = False


class PaneNotificationsResponse(BaseModel):
    """The bell's whole state in one answer."""

    enabled: bool = Field(
        default=True,
        description=(
            "Is the background sweep collecting new entries? False when "
            "[agentic_ide].pane_notifications is off — the list then only holds "
            "what was collected before."
        ),
    )
    watching: bool = Field(
        default=False,
        description=(
            "Is the sweep task actually running? An empty list has two very "
            "different causes — nothing has happened, or nobody is looking — "
            "and this is what tells them apart."
        ),
    )
    panes_watched: int = Field(
        default=0,
        description=(
            "How many panes the sweep holds state for. Zero while 'watching' is "
            "true means it has not completed a pass yet."
        ),
    )
    unread: int = 0
    notifications: list[PaneNotification] = Field(default_factory=list)


class ReadNotificationsRequest(BaseModel):
    ids: list[str] = Field(
        default_factory=list,
        description="Entries to mark read. Empty marks every one of them.",
    )


class NotificationsChangedResponse(BaseModel):
    ok: bool = True
    changed: int = Field(default=0, description="How many entries this call actually altered.")
    unread: int = 0


class TerminalActivity(BaseModel):
    """What one pane is DOING, and nothing about what it is doing it about.

    The skinny base of :class:`TerminalRecap`, and the whole answer of the
    badge's fast poll: the recap poll also schedules a summarizer pass over
    every pane's transcript, which is why it runs on a relaxed clock — and why
    the status badge that rode on it always lagged the pane by several
    seconds. This row costs one look at the pane's stamped reading, so it can
    be polled fast enough for the badge to feel live. One declaration for both
    rows, so the two polls cannot drift apart about what these fields mean.
    """

    key: str
    name: str
    status: str = Field(
        description="The pane's process status: 'pending', 'live', 'exited' or 'error'."
    )
    activity: str = Field(
        default="",
        description=(
            "Whether this pane's agent is still on the job: 'working' (its "
            "screen is moving), 'waiting' (alive and standing still), 'asking' "
            "(standing still with a question on screen), 'starting', 'exited' "
            "or 'failed'. Read from the terminal itself rather than from "
            "anything a particular CLI prints, so it holds for every coding CLI "
            "a pane can run, including ones added later. Empty for a plain "
            "terminal, which runs no agent."
        ),
    )
    activity_since: float = Field(
        default=0.0,
        description=(
            "When the pane entered that state (epoch seconds), so 'waiting' can "
            "be shown with how long it has been waiting. 0 when unknown."
        ),
    )
    worked: bool = Field(
        default=False,
        description=(
            "Has anything ever been asked of this pane — an instruction sent to "
            "it, or the conversation it resumed? It is what separates an agent "
            "that FINISHED from a terminal nobody has asked for anything: the "
            "same still screen, and not the same news."
        ),
    )


class TerminalRecap(TerminalActivity):
    """What one pane is doing, in the two lengths its header renders."""

    recap: str = Field(description="One clause for the pane header; the pane's width clips it.")
    recap_detail: str = Field(description="The several-sentence version, shown in the recap card.")
    source: str = Field(
        default="heuristic",
        description=(
            "Who wrote this recap: 'user' when the user wrote it themselves, "
            "'cli' when the pane's coding CLI named its own session, "
            "'model' when a brain summarized the pane, 'heuristic' when it was "
            "derived from the transcript by rule — which is what an install with "
            "no reachable provider always gets."
        ),
    )
    reason: str = Field(
        default="",
        description=(
            "Why this recap and not a better one: 'pinned', 'cli_title', 'summarized', "
            "'disabled', 'not_started', 'warming', 'working', 'queued' or "
            "'unavailable'. The UI turns it into a sentence, so a thin recap "
            "explains itself instead of looking broken."
        ),
    )
    writer: str = Field(
        default="",
        description=(
            "The model that wrote it, or the CLI that named the session. Empty otherwise."
        ),
    )
    note: str = Field(
        default="",
        description=(
            "What went wrong the last time this pane was summarized, scrubbed of "
            "anything credential-shaped. Empty whenever nothing has."
        ),
    )
    generated_at: float = Field(
        default=0.0,
        description=(
            "When the model wrote it, or when the user did. 0 for the "
            "transcript-derived recap, which is recomputed on every read."
        ),
    )


class RecapsResponse(BaseModel):
    workspace_id: str | None = None
    terminals: list[TerminalRecap] = Field(default_factory=list)


class ActivityResponse(BaseModel):
    workspace_id: str | None = None
    terminals: list[TerminalActivity] = Field(default_factory=list)


class LastPrompt(BaseModel):
    """The exact text a pane was last handed — the receipt, in full.

    Its own request rather than a field of the workspace state, and that split
    is deliberate: a composed brief runs to several thousand characters, and
    carrying every pane's copy in every poll was measured as waste worth
    removing. What the state keeps is the SHORT half (an excerpt, a length, a
    timestamp), which is enough to render the receipt; this is what the user
    gets when they click it open, and it is the only claim that can be checked
    word for word against what the agent was told.
    """

    name: str
    text: str = Field(description="The prompt as it was written into the pane, unabridged.")
    chars: int = Field(default=0, description="Length of ``text``.")
    at: float | None = Field(
        default=None, description="When it was delivered (epoch seconds); null if none was."
    )
    submitted: bool | None = Field(
        default=None,
        description=(
            "True when the agent accepted it and started, false when it is still "
            "sitting in the pane's input box, null when it could not be confirmed."
        ),
    )
    prompts_sent: int = Field(default=0, description="How many prompts this pane has been sent.")


class PromptHistoryItem(BaseModel):
    """One exact prompt in a pane's delivery history."""

    id: str = Field(description="Opaque stable id for this history entry.")
    sequence: int = Field(description="Delivery number within this pane.")
    text: str = Field(description="Exact prompt text, unabridged.")
    chars: int = Field(description="Length of ``text``.")
    at: float = Field(description="When it was delivered (epoch seconds).")
    submitted: bool | None = Field(
        description=(
            "True when the agent accepted it, false when it remained in the input "
            "box, null when delivery could not be confirmed."
        )
    )


class PromptHistoryResponse(BaseModel):
    """All prompt text still belonging to one pane, newest first."""

    name: str
    total: int = Field(description="How many prompts this pane is known to have received.")
    available: int = Field(description="How many exact prompt records are available here.")
    complete: bool = Field(
        description="False only when this pane predates durable prompt-history recording."
    )
    items: list[PromptHistoryItem] = Field(default_factory=list)


class RecapEdit(BaseModel):
    """A recap the user is writing for one pane themselves."""

    recap: str = Field(
        description=(
            "The header line. Empty clears a hand-written recap and hands the "
            "pane back to the automatic one."
        ),
        max_length=recap_engine.MAX_EDIT_HEADLINE * 4,
    )
    recap_detail: str = Field(
        default="",
        description="The longer version behind it. Optional; the header line stands alone.",
        max_length=recap_engine.MAX_EDIT_DETAIL * 2,
    )
