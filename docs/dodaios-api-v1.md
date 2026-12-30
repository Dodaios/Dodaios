# Dodaios Control API v1 (`/api/v1`)

Ultra-fast, uniform, agent-readable control surface for executing every action in the Dodaios Desktop App.

## Architecture

Dodaios Control API v1 provides two zero-overhead execution paths backed by a single `DodaiosActionRegistry` (`dodaios/api_v1/registry.py`):

1. **HTTP Surface (`/api/v1/*`)** — Mounted directly on the Dodaios FastAPI server (`dodaios/ui/web/server.py`).
2. **Direct In-Process Brain Tools (`dodaios/api_v1/brain_tools.py`)** — The Dodaios Brain calls `dodaios_api`, `dodaios_api_batch`, and `dodaios_api_catalog` directly in Python with zero HTTP or MCP overhead.

Under the hood, actions either interact directly with live in-process services (`EventBus`, `config_writer`) or dispatch directly into the FastAPI ASGI application via `httpx.ASGITransport(app=app)` — guaranteeing **100% coverage of every route** in the Desktop App with sub-millisecond latency.

---

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/health` | API v1 health, curated action count, domain count, and indexed FastAPI route count |
| `GET` | `/api/v1/catalog` | Discover actions and routes (`?domain=...&q=...&include_routes=true`) |
| `GET` | `/api/v1/docs.md` | Live, agent-optimized Markdown reference (`text/markdown`) |
| `GET` | `/api/v1/actions/{action_name}` | Full JSON Schema, description, and example payload for one action |
| `POST` | `/api/v1/invoke` | Execute one action (`{"action": "...", "params": {...}}`) |
| `POST` | `/api/v1/batch` | Execute multiple actions in parallel (`asyncio.gather`) or sequence |

---

## Response Envelope

Every `POST /api/v1/invoke` and `dodaios_api(...)` call returns the same strongly-typed envelope:

```json
{
  "ok": true,
  "action": "system.health",
  "duration_ms": 0.42,
  "data": {
    "api_v1": "ok",
    "action_count": 38,
    "route_count": 215,
    "server_health": {"status": "ok"}
  },
  "error": null
}
```

On failure:

```json
{
  "ok": false,
  "action": "unknown.action",
  "duration_ms": 0.05,
  "data": null,
  "error": {
    "code": "unknown_action",
    "message": "Unknown action 'unknown.action'. Call GET /api/v1/catalog or use 'http.call' for arbitrary FastAPI routes."
  }
}
```

---

## Parallel & Sequential Batching

Use `POST /api/v1/batch` (or `dodaios_api_batch`) to fan out independent calls concurrently with `asyncio.gather`:

```json
{
  "parallel": true,
  "calls": [
    {"action": "system.health", "params": {}},
    {"action": "models.active", "params": {}},
    {"action": "workspaces.list", "params": {}},
    {"action": "tasks.list", "params": {}}
  ]
}
```

Set `"parallel": false` for ordered workflows where each step depends on the previous one. Optionally pass `"stop_on_error": true` to abort remaining sequential steps on the first failure.

---

## Curated Actions by Domain

### `system`
- `system.health` (read) — Server health plus API v1 action/route counts.
- `system.routes` (read) — List all cached FastAPI routes (`domain`, `q`, `method`).
- `system.diagnostics` (read) — Module health and event-loop lag metrics.
- `system.config_get` (read) — Read the config or one `[section]`, without the protected sections (`dodaios/core/self_mod/forbidden.py`).
- `system.config_patch` (write) — Set `[table] key = value` like `PUT /api/control/config`: only allowlisted keys, checked against the schema, backed up and audited. A setting that asks first answers `needs_confirmation` with a `pending_id` for `POST /api/control/config/confirm`.

### `agentic_ide`
- `agentic_ide.sessions_list` (read) — List coding-agent chat sessions (`limit`, `surface`).
- `agentic_ide.session_create` (write) — Create a new coding-agent session (`title`, `runner`, `cwd`, `surface`).
- `agentic_ide.session_send` (write) — Send a prompt to a session (`session_id*`, `text*`).
- `agentic_ide.session_read` (read) — Read session state and messages (`session_id*`, `limit`).
- `agentic_ide.session_stop` (write) — Cancel an active turn (`session_id*`).
- `agentic_ide.runners_list` (read) — List available coding-agent runners.

### `workspaces`
- `workspaces.list` (read) — List open and saved coding workspaces.
- `workspaces.git_status` (read) — Inspect git branch, changes, and worktrees (`folder*`).
- `workspaces.search` (read) — Search workspace folders by name (`q*`, `limit`).

### `chat`
- `chat.history` (read) — List conversations or read one (`kind`, `cid`).
- `chat.send` (write) — Send a message to a session or the lead conversation (`text*`, `session_id`).
- `chat.traces` (read) — List recent traces or inspect one trace root (`root`, `limit`).

### `memory`
- `memory.dodaios_doc_read` (read) — Read the assistant's core persona document (`SOUL.md`).
- `memory.dodaios_doc_update` (write) — Save updated persona document content (`content*`).
- `memory.search` (read) — Search personal memory vault items (`q`, `limit`, `category`).
- `memory.remember` (write) — Store a new memory item or fact (`text*`, `category`).

  Everything else in the memory vault is the person's own: `http.call` to another
  `/api/memory/vault` route answers 403, and `/api/soul` leaves the memory pages out.
  The app's own assistant is no such client: it reaches the memory with its app actions.

The chat of an agent other than the lead gets no answer from the API v1.

### `skills`
- `skills.list` (read) — List installed skills (`brief`).
- `skills.search` (read) — Search skills by keyword or intent (`q*`, `limit`).
- `skills.read` (read) — Read a skill's instructions and metadata (`name*`).

### `models`
- `models.list` (read) — List configured providers or one provider's models (`provider_id`).
- `models.active` (read) — Read active brain provider and model status.
- `models.switch` (write) — Switch provider model or primary brain provider (`provider_id*`, `model`).

### `voice`
- `voice.status` (read) — Read live voice pipeline and call state.
- `voice.call_start` (write) — Start a live voice call (`provider`).
- `voice.call_stop` (write) — Hang up / stop the active voice call.

### `ui`
- `ui.navigate` (write) — Navigate the desktop sidebar via `NavigateSidebar` (`section*`, `target`, `target_id`).
- `ui.toast` (write) — Show an announcement/toast via `AnnouncementRequested` (`text*`, `kind`).
- `ui.state` (read) — Read UI bootstrap state.

### `tasks` & `workflows`
- `tasks.list` (read) — List scheduled and standing tasks (`status`).
- `tasks.create` (write) — Create a new task (`title*`, `prompt`, `schedule`).
- `workflows.list` (read) — List configured workflows.
- `workflows.trigger` (write) — Trigger a workflow run (`workflow_id*`, `inputs`).

### `http` (Universal Fallback)
- `http.call` (read/write) — Invoke **any** FastAPI route directly in-process via ASGI:

```json
{
  "action": "http.call",
  "params": {
    "method": "GET",
    "path": "/api/diagnostics/modules",
    "query": {},
    "body": null,
    "path_params": {}
  }
}
```

---

## Brain Tool Integration

Import tool specs and the async dispatcher directly from `dodaios.api_v1.brain_tools`:

```python
from dodaios.api_v1.brain_tools import (
    dispatch_dodaios_api_tool,
    get_dodaios_api_tool_specs,
)

specs = get_dodaios_api_tool_specs()  # dodaios_api, dodaios_api_batch, dodaios_api_catalog
result = await dispatch_dodaios_api_tool("dodaios_api", {"action": "system.health", "params": {}})
```
