# Agentic IDE rules

- **A recursive walk of a person's workspace skips `folders.consent_guarded_dirs(root)`.**
  On macOS a workspace rooted at `~/Library` walked into `Library/Containers` and showed
  "would like to access data from other apps" at every launch; nothing failed, so nothing
  was logged (#1492). `file_index.py` and `file_editing.py` apply it and
  `tests/unit/agentic_ide/test_walks_skip_app_data.py` checks only those two: a new
  `os.walk`/`rglob` over a project folder has to apply it itself.
