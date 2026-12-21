# Selective undo in a coding chat

Open **Time machine** under a completed answer. Check one file or individual
changes. A checkbox beside a pair replaces both sides together. Insertions,
deletions and equally sized replacements can be selected line by line.
Unequal replacements stay together. Selecting all lines of a newly created
file requests removal of the file. A deleted file is restored as a unit.

**Preview changes** compares the selection with the files on disk. Check the
paths and the added and removed lines before choosing **Undo changes**.
Overlapping changes require a decision. Keep the current text, restore the
earlier text or edit the result and preview again. When a location cannot be
identified, the editor shows the whole current file and never guesses a
replacement. Cancel or close the dialog to leave the workspace alone.

After applying, the chat shows a local history entry with the file name or
file count. Its undo or redo button opens a fresh preview for that operation.
Return to **Selection** to choose individual edits. **Copy patch** copies the
displayed text changes. You can also find the operation in the original turn's
history menu. Each operation records the actual bytes it changed, including manual
resolutions. It can itself be reversed selectively. New edits after a preview
require another review. The chat, branch, staged index and agent stay in place.
No commands from the conversation are executed.

## Capture and limits

- All local coding runners, including protocol adapters, share the same
  start and finish boundaries. A local Git checkout with access to the
  original project folder is required. Remote runs, interrupted captures,
  overlapping local runners and historical end-only checkpoints have no
  reliable pair. Legacy snapshot comparisons can include unrelated work.
- The comparison records filesystem changes during the turn. It cannot
  distinguish a manual save during that interval from a runner edit.
  Unsaved editor buffers are outside the comparison. Git ignores and text
  normalization apply. Save changes before previewing.
- The private Git index is seeded from the checkout. The chat receipt names
  the two trees and the original workspace. Checkpoints, base trees and
  applied edits live under local Git refs in the Dodaios namespace. Keep
  the checkout and chat history together. History can contain project text.
- The review covers regular UTF-8 files within the project, up to 192 KiB
  and 4,000 lines each, 200 changed paths and 2 MiB of distinct source
  blobs per review. Unsupported files are blocked. Links, credential-like
  paths, mode changes, missing parent folders and binary data are excluded.
  Newly ignored untracked files and paths in nested repositories are excluded too.
  Switching to another commit invalidates the preview.
- Review tokens bind the selection, operation history, current file contents,
  permissions and proposed writes. Applying rechecks every selected input
  and checks each file again just before replacement. Files are replaced
  individually. A failed operation attempts to roll back its own unchanged
  outputs. Other programs do not share the application lock, so a filesystem
  race or a crash cannot be made atomic across several files.
