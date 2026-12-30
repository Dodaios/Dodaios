# dodaios/society — Agent Society backend

The backend that carries the assistant's chat, approvals, routines and coding
threads. It was built for named agents, which left the product on 2026-11-11:
`retirement.py` archives every agent except the lead at each start, and the
Agents page cannot be opened. Their design pages are gone too; a comment that
cites `MASTERPLAN` or `agent-definition` means the
[last version in the history](https://github.com/Dodaios/Dodaios/tree/b3e7a2b0df99508c0e18bc7ea5cd485e9e7c9ab0/docs/agent-society).
Teams, meetings and the 3D island were removed on 2026-12-29; older databases may
still hold their tables, which nothing reads.

| Module | Role |
|---|---|
| `events.py` | the typed envelope and every enum that crosses layers (parity-tested against `society_schema.sql` and `src/lib/societyApi.ts`) |
| `failure_reasons.py` | the typed vocabulary every refusal speaks, with retry hints |
| `society_schema.sql` / `store.py` | `data/society.db`: roster, append-only board, rooms, knowledge staging, approvals, meta — persist-before-publish |
| `bus.py` | observer fan-out of stored envelopes; a wedged observer can never block an append |
| `roster.py` | agent records: adopt-before-mint by name, one lead (Dodaios), typed validation, NO chat-session column (`society:<agent_id>` is a pure function) |
| `capabilities.py` | ONE catalog over plugins, CLIs, MCP servers, active skills and core tools; dispatch and app-control tools are never granted |
| `focus.py` | deterministic focus + approval-rule derivation from title/description — no model call |
| `rooms.py` | bounded discussions: 2–6 members, ≤3 rounds, ≤10 messages, silence allowed, restart-safe |
| `scheduler.py` | the only path from an ASSIGN to work: kill switch, tier wall, depth ≤ 2, target, budgets, caps; refusals are VETO envelopes |
| `bridge.py` | mission envelopes → board (attributed to the owning agent, else the lead) |
| `approvals.py` | the unattended ask-queue: require > always-allow > tier vs ceiling; expiry parks, never drops |
| `command_lines.py` | which app commands a shell line runs and what they do, for the ask-first rules |
| `routines.py` | per-agent routines as tagged Automations tasks |
| `surface.py` | the `society` chat surface: per-session hands (grant/focus/deny), the briefing, the ecosystem card |
| `memory_books.py` | isolated USER.md and MEMORY.md notebooks, journaled legacy migration and locked atomic updates |
| `memory.py` | personal profile and memory head and own-note recall for ordinary agents, remember, note; existing shared pages, promotion, dismissal and overview remain available for user management, without automatic agent access; every touch is a `DIGEST kind=memory` on the board |
| `checkpoints.py` | what an agent is doing, named as a place, derived from the board by trusted rules (paused, gate, meeting, archive after a memory touch with a 60 s hold, desk, idle); persists the roster row and publishes `SocietyCheckpointChanged` |
| `agent_tools.py` | `society_message_agent` (one typed envelope to ONE teammate), `society_wiki_note` (personal memory / note only), `society_memory_recall` (own notes only), `society_shell` (the agent's own contained shell); explicit user-wiki tasks use separately granted wiki tools |
| `shell.py` | the shell backend seam: `LocalBackend` now (local by decision), path containment, caps |
| `browser/` | the agent's browser: one-click venv install of browser-use, the in-venv runner, per-agent persistent profiles + login sessions, `society_browser` |
| `learning.py` | automatic learning: turn digest → skill in the agent's own namespace, `society_run_skill`, promotion to the global registry as a draft |
| `quests.py` | the Quest Board: a job the person posts becomes ONE `ASSIGN` to the agent deterministic routing picks (focus overlap, name/title, description words); nobody fits → the foundry forges the seed teammate for the quest's capability, else the one generalist `Runner`; the lifecycle is read back off the trace (CLAIM → running, RESULT → done/failed, VETO → failed) and pushed as `SocietyQuestChanged` |
| `seeds.py` | the starter team (Scout + Archivist, no longer seeded: `runtime.py` ignores `seed_starter_team`) and proposals from connected capabilities |
| `retirement.py` | archives every agent except the lead at start and switches its routines off |
| `chat_binding.py` | roster row → canonical `agent_chat` session; delivers board envelopes as framed turns |
| `runtime.py` | the lazily built singleton wiring all of it; `current_runtime()` for the surface |

REST: `dodaios/ui/web/society_routes.py` (`/api/society/…`, dynamic CLI `dodaios api society …`).
Contract test: `tests/contract/test_society_substrate.py`. Unit tests: `tests/unit/society/`.

Rules that bind everything here (see AGENTS.md):

- Nothing initializes on the boot critical path (AP-26): the runtime is built on the first
  REST call or chat binding.
- All writes to the board go through `ToolExecutor.execute()`-gated actions (AP-3); the
  scheduler — trusted Python, not an LLM — is the only component that turns `ASSIGN` events
  into worker spawns, and no spawn tool ever enters an agent tool set (AP-5/AP-14).
- Enums crossing Python ↔ SQL ↔ Pydantic ↔ TS ↔ UI use the five-layer pattern plus a parity
  test (AP-4): add a member in `events.py` first, then follow the parity test.
- Hard no-harm rule: no capability in this package may message, probe, or act on
  non-consenting external parties at scale.

Frontend seam: `src/components/society/data.ts` swaps its sample roster for
`GET /api/society/agents` (rows are `SocietyAgentRow` in `src/lib/societyApi.ts`, snake_case).
