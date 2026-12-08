# Agent chat rules

- **A split class reads patchable names through its host module at call time.**
  `service_parts/*` use `_s.<name>` (`dodaios.agent_chat.service`) and tests patch
  `dodaios.agent_chat.service.<name>` (`resolve_runner`, `run_brain_turn`, `session_runner`,
  `_claude_cli_installed`) (#1996). A `from ...service import name` in a part binds the
  original and the patch misses. `service.py` keeps imports only its parts use (`F401` is
  off for it): grep `_s.<name>` before deleting one.
- **`runner_cli/` is the other pattern** (#1986). Only the names tests patch go through
  `_rc.<name>` (`runner_cli/__init__.py`: `claude_argv_prefix`, `_account_env`, `_which`,
  `_run_cli_once` ...); the rest is imported directly. A new patchable name is read as `_rc.name`
  and exported from `__init__`. A test patches the facade, or the module that reads the name.
- **Write chat history off the event loop.** `store.append_event` runs under
  `asyncio.to_thread` (`service_parts/events.py`). A commit on the loop once took 15 s on a
  full disk and froze the Dodaios Bar mid-dictation, so the key release never pasted (#1764).
  A streamed event must not wait on SQLite on the loop thread.
