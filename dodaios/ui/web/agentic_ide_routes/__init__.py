"""REST + WebSocket API for the Agentic IDE.

Every action of the feature is an endpoint (the CLI-first contract): the wizard,
the terminal grid, the voice commands and the ``jarvis`` CLI all drive the same
routes, so a pane's behaviour and a spoken command can never drift apart.

Endpoints (prefix ``/api/agentic-ide``):

* ``GET    /state``                      → front workspace + every open one + limits
* ``GET    /agents``                     → Claude Code / Codex install status
* ``GET    /folders``                    → browse folders (no path = start points)
* ``GET    /folders/native``             → can this machine show the OS folder window?
* ``POST   /folders/native``             → open it and return what was picked
* ``POST   /folders/create``             → make one new folder inside an existing one
* ``POST   /terminal-target/open``       → open a path printed by one terminal
* ``POST   /terminal-target/reveal``     → show a workspace path in the file manager
* ``GET    /workspaces``                 → every open workspace, in tab order
* ``PUT    /workspaces/order``           → reorder workspace tabs via drag and drop
* ``GET    /workspaces/{id}/files``      → browse that workspace's file tree
* ``GET    /workspaces/{id}/file``       → stream one workspace file in-app
* ``GET    /workspaces/{id}/file-preview`` → readable text or a binary preview
* ``PUT    /workspaces/active``          → bring one to the front (null = wizard)
* ``PATCH  /workspaces/{workspace_id}``  → rename one workspace tab
* ``DELETE /workspaces/{workspace_id}``  → close that one and stop its agents
* ``POST   /session``                    → open ANOTHER workspace (folder + terminals)
* ``DELETE /session``                    → close the front one and stop every agent
* ``GET    /resume``                     → the last workspace, offered back
* ``POST   /resume``                     → reopen it (same panes, same places)
* ``DELETE /resume``                     → forget it and start fresh
* ``PUT    /mode``                       → focused coding mode on/off
* ``GET    /ui-preferences``             → remembered terminal text size
* ``PUT    /ui-preferences``             → remember another one (survives restarts)
* ``GET    /accounts``                   → which subscription new terminals use
* ``PUT    /accounts/active``            → switch it (open panes keep theirs)
* ``POST   /terminals``                  → open one more pane (split)
* ``POST   /terminals/batch``            → open N more panes at once
* ``DELETE /terminals/agent/{agent}``    → close every pane of one coding CLI
* ``POST   /fanout``                     → run ONE task across several agents
  (open the panes, divide the work, brief each one, report who was reached)
* ``GET    /terminals/{name}/report``    → what one named terminal is doing
* ``GET    /screens``                    → read-only screen snapshots of up to 8 panes
* ``PATCH  /terminals/{terminal}``       → give that pane another call-sign
* ``POST   /terminals/{name}/archive``   → hide or restore a chat in the session list
* ``GET    /terminals/{name}/prompts``   → every prompt handed to that pane
* ``POST   /terminals/{name}/prompt``    → type a prompt into it and press Enter
* ``POST   /terminals/{name}/attach``    → drop/paste files onto a pane
* ``GET    /voice-attachments``          → every pending orb-drop receipt
* ``GET    /terminals/{name}/voice-attachments`` → pending orb-drop receipts
* ``DELETE /terminals/{name}/voice-attachments/{batch_id}`` → cancel one drop
* ``WS     /pty/{name}``                 → the pane's live terminal stream

``{name}`` accepts the call-sign ("t2", "T2") or a spoken phrase containing it
in any of the ways a position is said ("terminal two", "the second terminal"),
so a voice command reaches the right pane without exact spelling.
"""

# ruff: noqa: E402, F401

from __future__ import annotations

import logging

from fastapi import APIRouter

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agentic-ide", tags=["agentic-ide"])

# Names the moved code reads through this module at call time, so a patch on it takes effect.
from fastapi import HTTPException

from dodaios.agentic_ide import (
    agent_transcript,
    change_authors,
    delete_undo,
    drop_analysis,
    drops,
    editor_backups,
    file_editing,
    file_search,
    git_changes,
    layout_tree,
    native_picker,
    notifications,
    outside_files,
    pane_changes,
    prompt_attachments,
    prompt_history,
    recap_engine,
    recents,
    resume_store,
    screen_feed,
    ts_diagnostics,
    workspace_catalog,
)
from dodaios.agentic_ide import python_intel as python_intel_module
from dodaios.agentic_ide.activity import has_work_behind_it
from dodaios.agentic_ide.agent_sessions import has_conversation
from dodaios.agentic_ide.device import device_name
from dodaios.agentic_ide.fleet_actions import (
    close_agent_terminals,
    terminals_closed_event,
    wait_for_prompt_ready,
)
from dodaios.agentic_ide.folder_view import folder_of as folder_of_view
from dodaios.agentic_ide.folders import (
    create_folder,
    is_listing_cut,
    list_dir,
    list_workspace_dir,
    resolve_folder_path,
    search_folders,
    start_points,
)
from dodaios.agentic_ide.names import default_names
from dodaios.agentic_ide.session import (
    AGENT_DISPLAY,
    INHERIT_PLACEMENT,
    MAX_PANES_PER_REQUEST,
    MAX_PROMPT_CHARS,
    MAX_WORKSPACES,
    PlacementError,
    SessionError,
    SessionNotReady,
    accepts_prompts,
    account_home,
    agent_argv,
    coding_mode_event,
    get_registry,
    prompt_sent_event,
    sanitize_prompt,
    terminals_added_event,
    workspace_changed_event,
)
from dodaios.agentic_ide.terminal_input import classify_terminal_input, is_terminal_report_only
from dodaios.core import presence
from dodaios.core.workspace_view import view_from_legacy_chat_flag
from dodaios.ui.web.agentic_ide_routes import (
    attachments,
    overview,
    panes,
    prompt_writer,
    terminal_io,
    terminal_views,
    workspace_files,
    workspaces,
)
from dodaios.ui.web.agentic_ide_routes.attachments import (
    _analyze_drops,
    _delivery_payload,
    _split_payload,
    _unknown_terminal_detail,
    all_terminal_voice_attachments,
    fanout,
    remove_terminal_voice_attachments,
    terminal_attach,
    terminal_voice_attachments,
)
from dodaios.ui.web.agentic_ide_routes.common import (
    _ACCOUNT_FIELD_DESCRIPTION,
    DROP_DETAIL_MAX_CHARS,
    MAX_PROMPT_ATTACHMENTS,
    SPAWN_READY_TIMEOUT_S,
    _announce_coding_mode,
    _announce_workspace,
    _native_picker_lock,
)
from dodaios.ui.web.agentic_ide_routes.models import (
    ActivateWorkspaceRequest,
    ActiveAccountRequest,
    ActivityResponse,
    AddTerminalRequest,
    AddTerminalsRequest,
    AgentsResponse,
    AgentStatus,
    ArchiveTerminalRequest,
    AutoSwitchRequest,
    ChangeAuthorItem,
    ChangedFileItem,
    CloseTerminalsRequest,
    CopyWorkspaceEntryRequest,
    CreateFolderRequest,
    CreateFolderResponse,
    DeleteWorkspaceEntryRequest,
    DiffHunkItem,
    DiffLineItem,
    EditorBackupRequest,
    EditorTabsRequest,
    EditorTabState,
    FanOutRequest,
    FolderItem,
    FoldersResponse,
    ForkTerminalRequest,
    GrantOutsideFileRequest,
    LastPrompt,
    LaunchPreset,
    LaunchPresetAgent,
    LaunchPresetsRequest,
    LayoutWeightsRequest,
    ModelFallbackRequest,
    ModeRequest,
    MoveTerminalRequest,
    MoveWorkspaceEntryRequest,
    NativePickerSupport,
    NativePickRequest,
    NativePickResponse,
    NotificationsChangedResponse,
    OpenTerminalTargetRequest,
    PaneChangedFileItem,
    PaneChangesResponse,
    PaneFileDiffItem,
    PaneNotification,
    PaneNotificationsResponse,
    PicksRequest,
    PlaceRequest,
    PromptAttachment,
    PromptHistoryItem,
    PromptHistoryResponse,
    PromptRequest,
    ProviderFailoverRequest,
    PythonIntelRequest,
    ReadNotificationsRequest,
    RecapEdit,
    RecapsResponse,
    RecentItem,
    RecentsResponse,
    RefoldRequest,
    RenameTerminalRequest,
    RenameWorkspaceRequest,
    ReplaceInFilesRequest,
    ResolveRequest,
    ResolveResponse,
    RestoreWorkspaceEntryRequest,
    ResumeOffer,
    ResumeTerminal,
    ResumeWorkspace,
    SaveWorkspaceFileRequest,
    SearchResponse,
    SpawnGroupRequest,
    StartSessionRequest,
    SurfaceContextRequest,
    SwitchSeatRequest,
    TerminalActivity,
    TerminalOrderRequest,
    TerminalRecap,
    TerminalRequest,
    TerminalTextSizeRequest,
    TransferTerminalRequest,
    WorkspaceCard,
    WorkspaceChangesResponse,
    WorkspaceEntryRequest,
    WorkspaceFileDiffResponse,
    WorkspaceFileItem,
    WorkspaceFilePreviewResponse,
    WorkspaceFilesResponse,
    WorkspaceOrderRequest,
    WorkspacesResponse,
    WorkspaceTextFileResponse,
    WorkspaceViewName,
)
from dodaios.ui.web.agentic_ide_routes.overview import (
    _AGENT_CHECKOUTS_TTL_S,
    _agent_checkouts,
    _agent_checkouts_of,
    _checkout_folder,
    _CheckoutReading,
    _diff_item,
    _list_typed_folder,
    _pane_events,
    _pane_of,
    _pane_record,
    _quick_agent_catalog,
    _read_checkout,
    _read_pane_changes,
    create_new_folder,
    get_agents,
    get_folders,
    get_pane_changes,
    get_pane_file_diff,
    get_panes,
    get_runtime,
    get_state,
    get_state_brief,
    get_workspace_changes,
    get_workspace_file_diff,
    get_workspace_files,
    native_picker_support,
    open_native_picker,
    search,
    stop_runtime,
)
from dodaios.ui.web.agentic_ide_routes.panes import (
    OffloadOnQuitRequest,
    _model_fallback_status,
    _provider_failover_status,
    add_terminal,
    add_terminals,
    archive_terminal,
    close_terminal,
    close_terminals,
    close_terminals_by_agent,
    forget_resume_offer,
    fork_suggestion,
    fork_terminal,
    get_accounts,
    get_auto_switch,
    get_launch_presets,
    get_model_fallback,
    get_offload_on_quit,
    get_provider_failover,
    get_ui_preferences,
    get_workspace_layout,
    move_terminal,
    place_terminal,
    place_workspace,
    put_offload_on_quit,
    refold_workspace,
    rename_terminal,
    set_active_account,
    set_auto_switch,
    set_launch_presets,
    set_layout_weights,
    set_mode,
    set_model_fallback,
    set_provider_failover,
    set_surface_context,
    set_ui_preferences,
    switch_seat,
    transfer_terminal,
)
from dodaios.ui.web.agentic_ide_routes.prompt_writer import (
    PromptWriterOption,
    PromptWriterRequest,
    PromptWriterState,
    _current_prompt_writer,
    _persist_prompt_writer,
    _provider_label,
    _safe_int,
    _tool_model_option,
    _tool_model_usable,
    _writer_candidates,
    _writer_options,
    prompt_writer_state,
    set_prompt_writer,
)
from dodaios.ui.web.agentic_ide_routes.terminal_io import (
    agentic_pty,
    terminal_prompt,
)
from dodaios.ui.web.agentic_ide_routes.terminal_views import (
    _activity_fields,
    _pane_for_recap,
    _picks_now,
    _recap_row,
    _terminal_or_http_error,
    _with_prompt_receipts,
    clear_terminal_recap,
    get_activity,
    get_last_prompt,
    get_prompt_history,
    get_recaps,
    pane_screens,
    refresh_terminal_recap,
    set_terminal_recap,
    terminal_conversation,
    terminal_interrupt,
    terminal_picks,
    terminal_report,
    terminal_start,
    terminal_timeline,
)
from dodaios.ui.web.agentic_ide_routes.workspace_files import (
    _TERMINAL_LOCATION_SUFFIX,
    _WORKSPACE_FILE_CSP,
    _WORKSPACE_HEX_PREVIEW_BYTES,
    _WORKSPACE_MEDIA_TYPES,
    _WORKSPACE_PREVIEW_MAX_CHARS,
    _editor_location,
    _launch_target,
    _launch_terminal_target,
    _printed_path,
    _read_workspace_file_preview,
    _resolve_terminal_target,
    _resolve_workspace_file,
    _text_file_response,
    _workspace_folder,
    _workspace_media_type,
    copy_workspace_entry,
    create_workspace_entry,
    delete_editor_backup,
    delete_recent,
    delete_workspace_entry,
    get_editor_state,
    get_recents,
    get_typescript_diagnostics,
    get_workspace_file,
    get_workspace_file_list,
    get_workspace_file_preview,
    get_workspace_head_text,
    get_workspace_text_file,
    get_workspace_text_file_version,
    grant_outside_file,
    move_workspace_entry,
    open_terminal_target,
    put_editor_backup,
    put_editor_tabs,
    python_intel,
    replace_in_workspace_files,
    restore_workspace_entry,
    reveal_terminal_target,
    save_workspace_text_file,
    search_workspace_files,
)
from dodaios.ui.web.agentic_ide_routes.workspaces import (
    _NEW_CODING_AGENT_INSTEAD,
    _NOT_AN_APP_ACTION,
    _installed_agents,
    _unwrap_file_uri,
    activate_workspace,
    clear_notification,
    clear_notifications,
    close_workspace,
    end_session,
    get_notifications,
    get_project_workspaces,
    get_resume_offer,
    get_workspaces,
    read_notifications,
    remove_workspace,
    rename_workspace,
    reorder_workspace_terminals,
    reorder_workspaces,
    resolve_folder,
    restore_saved_workspace,
    resume_workspace,
    start_session,
)
from dodaios.ui.web.control_auth import person_at_window
from dodaios.ui.web.surface_security import credentials_valid, is_loopback_request

router.include_router(overview.router)
router.include_router(workspace_files.router)
router.include_router(workspaces.router)
router.include_router(panes.router)
router.include_router(terminal_views.router)
router.include_router(attachments.router)
router.include_router(terminal_io.router)
router.include_router(prompt_writer.router)

__all__ = ["router"]
