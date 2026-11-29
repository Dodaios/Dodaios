---
status: Draft
updated_at: "2026-11-28"
---

# Devin asynchronous thread events

These are proposed `notice` subkinds on the existing persisted chat event stream, not a new bus or WebSocket. `GET /api/agent-chat/sessions/{session_id}` returns persisted events; `/api/agent-chat/sessions/{session_id}/ws` sends a snapshot and then `{type: "event", event: {seq, ts_ms, kind, payload}}`. Reconnect with `after=<last-seq>`; the store assigns sequence numbers. Install and sign-in progress already use `CliInstallProgress` and `CliConnectProgress` on the existing event bus.

| `notice` payload `kind` | Producer | Consumer | Payload | Retry / failure |
|---|---|---|---|---|
| `devin_cloud_still_working` | Cloud watcher, after ten quiet minutes | Thread view and Stop control | `cloud_url` (validated link), `turn_id` | Persist once per quiet turn; a reconnect replays the stored event. No automatic cloud prompt. |
| `devin_cloud_end_confirmed` | Cloud status reader, only after Devin reports an end | Thread view and next-send gate | `cloud_url`, `cloud_session_id` | Update `devin_thread_state.cloud_end_confirmed_ms` before publishing. Repeat confirmation is idempotent. |
| `devin_cloud_stop_warning` | Stop handler, after cancelling the reply | Thread view | `cloud_url`, `turn_id` | Persist even when the relay cannot confirm an end. Reopen also derives the warning from `devin_thread_state`; no replay to Devin. |
| `devin_cloud_approval_waiting` | ACP permission bridge | Thread view and approval card | `approval_id`, `turn_id` | The bridge waits without auto-approval. A restart interrupts the pending request; no broker or dead-letter queue exists. |

The existing `assistant_text`, tool, approval and turn-end events carry Devin's normal stream. They are not duplicated under new event names. Each new payload omits prompts, credentials and local file contents. The cloud URL must be rejected if it is not an approved Devin HTTPS origin or contains a bearer-like secret; the UI must not open an unchecked URL.
