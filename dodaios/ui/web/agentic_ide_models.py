"""Response and request shapes of the IDE's file, folder, editor and resume routes.

Kept apart from :mod:`.agentic_ide_routes`, which imports every one of them
back: the routes module had grown past what one file should hold, and these
shapes are plain data with nothing of the routes' own behaviour in them.
"""

from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, BaseModel, Field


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
    status: str = Field(
        description="'modified', 'added', 'deleted', 'untracked', 'conflicted' or 'unchecked' "
        "(behind a filter of the repository, so git cannot tell)."
    )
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
    mode: Literal["edit", "diff"] = "edit"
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
    """Undo a delete: put the copy kept under ``undo_id`` back where it was."""

    # Not called a token: the app-action catalog leaves out whatever carries one.
    undo_id: str = Field(
        min_length=1,
        max_length=64,
        validation_alias=AliasChoices("undo_id", "token"),
        description="The undo_token the delete returned.",
    )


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
