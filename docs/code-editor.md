# Code editor (Agentic IDE)

The Agentic IDE has a code editor for working by hand beside the coding
agents. It lies over the terminal grid; **Terminals** in its tab bar brings the
terminals back without closing a file.

## Using it

| Action | How |
| --- | --- |
| Open a file | Click it in the side panel's **Folder** tab, or **Ctrl+P** and type part of its name (`name:42` jumps to line 42) |
| Open a file an agent printed | Click its path in a terminal: the file opens here, at the printed line. Dragging across a path to select it does not open it. **Ctrl/Cmd+click** opens web links, and hands a path to the system app when the editor is not on screen |
| Edit and save | Type, then **Ctrl+S** (**Ctrl+Shift+S** saves every open file). A dot on the tab means unsaved changes |
| New file / new folder | The buttons in the Folder tab's header, or right-click. The entry goes into the selected folder, next to the selected file, or into the workspace root when nothing is selected. A name with slashes (`src/new.py`) creates the folders on the way |
| Rename | **F2** or right-click |
| Delete | **Del** or right-click; the entry goes to the system trash |
| Select several | **Ctrl/Cmd+click** adds a row, **Shift+click** selects a range; delete, cut, copy and drag act on the whole selection |
| Move, copy | Drag rows onto a folder (or the empty space for the root), or **Ctrl+X / Ctrl+C** then **Ctrl+V** on the target. Pasting into the same folder makes a "copy" |
| Right-click a file or folder | The menu opens at the pointer and acts on that row: new file or folder, open in the editor or on this computer, show it in the system file manager (**Shift+Alt+R**), open a terminal in that folder, find in folder (**Shift+Alt+F**), cut, copy, paste, copy path (**Shift+Alt+C**), copy relative path (**Ctrl+K Ctrl+Shift+C**), rename, delete. Right-click the empty space for the workspace root |
| Editor groups side by side and stacked | Right-click a file and choose **Open to the side** (or **Ctrl+Enter** on it in the Folder tab): it opens in the group to the right of the one you are in, or in a new group when there is none. The split button at the right of a tab bar, and **Split right** in a tab's menu, show that tab's file again in a new group beside it. Every group has its own tabs, breadcrumbs and file actions. Drag a divider to resize two neighbours (double-click: equal sizes). Tabs drag: along a tab bar to reorder them, onto another group's tab bar or the middle of its text to move them there, and onto the left, right, top or bottom of a group's text to open a new group on that side, so the tabs of one group can be pulled apart into columns, rows, or both (one file on top, two side by side below it). While a tab is dragged, each group outlines where it can be dropped and highlights the side it would take. The group you last clicked in has the keyboard: files you open next go to it, and **Ctrl+S**, **Ctrl+W**, **Ctrl+Tab** and the status bar follow it. Closing a group's last tab closes the group. Reopening the app brings the tabs back in one group |
| Compare two files | Right-click one file and choose **Select for compare**, then right-click another and choose **Compare with …**: the two open side by side, the second one editable |
| Search in all files | **Ctrl+Shift+F** opens the **Search** tab: match case, whole word, regular expressions, include/exclude globs, and **Replace all** (a second click confirms; files with unsaved changes are left out) |
| See what changed | Coloured marks in the gutter (added, modified, deleted lines against the last commit), the **Changes** tab, or **Show changes**: the file against the last commit, editable on the right |
| Debug a program | Click left of a line number to set a breakpoint, then start the file from the side panel's **Debug** tab; the paused program's state can be attached to a thread's message ([debug-sessions.md](debug-sessions.md)) |
| Rendered view | **Ctrl+Shift+V** for Markdown, HTML and SVG |
| Long lines | Wrap at the right edge of the editor, so a line never runs off-screen and there is no sideways scrolling. The line number stays on the first row of the line |
| Follow mode | **Follow mode** above the text lays one file out over as many columns as the width fits (two to six), each continuing on the line after the last full line of the column before it. Scrolling any column scrolls them all; the arrow keys walk the cursor from the bottom of one column into the top of the next and back, and typing works in every column. The setting belongs to the tab; a reload starts it off |
| Encoding, line endings | Click them in the status bar: reopen or save with another encoding, switch between LF and CRLF |
| Tabs | **Ctrl+W** closes, **Ctrl+Tab** switches, **Ctrl+Shift+T** reopens the last closed tab. A single click opens a preview tab (italic) that the next single click replaces; a double click or an edit keeps it |

Every file type opens:

- Text and code open in the locally bundled Monaco editor. It offers
  completions, hovers and syntax errors for
  JSON, CSS/SCSS/Less, HTML and TypeScript/JavaScript, and completions,
  hovers and go-to-definition for Python (the workspace is the import root,
  so its own packages resolve). **Ctrl+Space** asks for suggestions.
- Text in other encodings opens too: UTF-16 with a byte-order mark, and
  legacy code pages (Windows-1252, Cyrillic, Greek, …) detected and saved
  back in the same encoding.
- PDFs, images, audio and video open in built-in viewers.
- Word, Excel, PowerPoint and e-book files show the text read out of them.
- Binaries and files over 5 MB get a read-only look inside.

Non-text files also offer **Open on this computer** for editing them in their
own app.

## Syntax highlighting

The File tab and Folder can show source while the editor downloads. The
preview and editor use the same local TextMate grammar and VS Code Dark+
or Light+ syntax colors. The app's theme still controls the background,
default text, selection and widgets. A theme change recolors open files.
The editor keeps its language services and bracket colors. A project or
extension that supplies semantic colors in VS Code can produce different
results here.

A conversation can prepare the first referenced grammar. After a link
click the browser can prepare the next visible link’s grammar on idle.
Neither step reads a file. A visible Folder can prepare the shared
tokenizer. When the pointer stays on a file, idle callbacks can warm
scanners on up to 12 lines from the existing hover read. Moving away or
opening a file stops that work. No tokenized file content is cached.
Folder previews use only a fresh or pending read for a clean edit tab.
They never request a second copy or replace an unsaved buffer.
Grammars are shared by language from Shiki's bundled set. The preview
processes at most 100 source lines. Deeper links go to the editor, which
tracks multiline state as the file changes. Languages without a matching
grammar use Monaco's own tokenizer. Unknown files remain plain text.

To check the first frame, build the frontend, install Playwright with
Chromium and run `node scripts/bench/editor_open.cjs` from the repository
root with the project Python environment active. Set `CHROMIUM` for a
system browser or `PYTHON` for a specific interpreter. The test creates a
temporary project and clicks actual chat links. It holds the editor module
back until it sees a colored preview, then checks the first editable
frames. It also opens `hello.c` from Folder, checks the first frame in
both themes and prints timings for comparison on the same machine.

## Nothing typed is lost

- Open tabs and unsaved text survive closing or restarting the app. Unsaved
  text is backed up a moment after typing pauses (per user, per IDE instance,
  outside the workspace) and laid back over its file on the next start.
- If the file changed on disk meanwhile, the restored buffer shows the
  conflict bar instead of overwriting the newer file.
- An unsaved buffer also holds off the automatic reload after a new frontend
  build.

## Working beside agents

- When an agent changes a file you have open, a clean buffer follows the disk
  by itself.
- When you have unsaved edits at that moment, a bar offers **Load their
  version** or **Keep mine**. A save never silently overwrites an agent's
  edit: every save names the version it was based on, and the server refuses
  a mismatch.
- Saves are atomic and keep the file's line endings, encoding, byte-order
  mark and file mode. A file that mixes line endings shows a note first,
  because a save writes one ending throughout.
- Paths inside `.git` are refused, including through a symlink.

## Platforms

- Windows: verified in the desktop app's WebView2 build.
- macOS: pywebview's WKWebView host takes some Command shortcuts before the
  page. `dodaios/ui/macos_editor_keys.py` routes **Cmd+W** to the page so it
  closes an editor tab instead of the window; **Cmd+Z** reaches the editor
  through the native undo. Not yet checked on a Mac.
- Linux: pywebview's GTK and Qt hosts do not intercept keys, so the shortcuts
  reach the page directly. Not yet checked on a Linux desktop.

## Checklist

- [x] New File / New Folder create in the selected folder, or next to the
      selected file, or in the workspace root when nothing is selected
- [x] Unsaved buffers survive closing or restarting the app (open tabs and
      unsaved text come back)
- [x] Search in all files (Ctrl+Shift+F), with replace
- [x] Edit text files in encodings other than UTF-8 (Windows-1252, UTF-16, …)
- [x] Explorer: drag to move, multi-select, copy and paste entries
- [x] Warn before a save turns mixed line endings into one
- [x] Shortcuts on macOS: Cmd+W routed to the page (code-level; awaiting a
      check on a real Mac) — Linux needs no routing
- [x] TypeScript/CSS/HTML language services and git change markers in the
      gutter
- [x] Python completions, hovers and go-to-definition (F12 / Ctrl+click,
      also into other workspace files), from jedi's static analysis

## Where it lives

- Backend: `dodaios/agentic_ide/file_editing.py` (read, save, create, copy,
  move, delete, encodings), `file_search.py` (search and replace),
  `editor_backups.py` (open tabs and unsaved text), `python_intel.py`
  (Python completions, hovers, definitions), and the
  `/workspaces/{id}/` routes `text-file`, `text-file/version`, `head-text`,
  `file-list`, `search`, `search/replace`, `python/{action}`,
  `editor-state`, `entries`,
  `entries/copy`, `entries/move` and `entries/delete` in
  `dodaios/ui/web/agentic_ide_routes.py`.
- Frontend: `components/agentic/editor/`, `store/codeEditor.ts`, the Folder
  and Changes tabs in `components/agentic/sidePanel/explorer/ExplorerPanel.tsx`
  and the Search tab in `components/agentic/sidePanel/search/`.
