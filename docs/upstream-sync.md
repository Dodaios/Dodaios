# Staying in sync with upstream

This fork tracks `Dodaios/Dodaios` (remote `upstream`) with a real `git merge`, never a
squash and never a cherry-pick series. A merge records upstream's history as an ancestor,
so the next sync only shows what is new and nothing already settled conflicts again.

## Routine

```bash
git fetch upstream
git worktree add -b <agent>/upstream-sync <path> origin/main   # never the shared checkout
cd <path> && git merge upstream/main
```

Resolve conflicts by the policy below, run `python scripts/ci/run_gates.py`, run the
tests the diff reaches, then land with `python scripts/agent_land.py`.

**Merge the pull request with a merge commit** (`gh pr merge --merge`). A squash or a
rebase merge drops the second parent, and the next sync re-conflicts on everything.

## Policy per area

| Area | Rule |
|---|---|
| Voice, wake word, TTS, realtime | The fork keeps its own stack. Upstream's bundled "Dodaios" detector is one more wake engine here (`engine = "dodaios"`), never the only one; the live call card and `google_call_*` are not imported. |
| `dodaios/agent_chat`, `agent_runtimes`, `ui/web/agent_chat_routes` | The fork keeps its own `AgentChatStore` and its mixins. Upstream re-architected the store (blob offload, handoff store, selection and PR mixins, new columns) and a hybrid corrupts the chat database. Port these by feature, with a migration. |
| Everything else | Upstream wins unless it deletes a product feature the fork ships. Never accept an upstream deletion of a feature. |
| JSON catalogs, locales, snapshots | Merge by key; regenerate generated files instead of hand-merging them. |
| Canopy (`canopy/`, `Harbor/`, `unreal/`) | The source stays in the tree so later merges stay clean, but nothing mounts it: no route, sidebar entry or button. It needs a 712 MB installer that no release publishes. Wire it only when that installer exists. |
| Product wording and names (locales, `nav.*`, fork-only pages such as My Pets and Folio) | The fork's wording wins for a key both sides changed. Keys only upstream added are taken. |
| Tests | A test follows the code it covers. When upstream's test asserts a feature the fork did not import, keep the fork's version of that test and list the feature below. |
| Ratchet baselines (`scripts/ci/*-baseline.json`) | Regenerate with `--update --allow-increase` after a merge and say so in the merge commit. Never hand-merge them. |
| `README.md`, release notes, changelog | Take upstream only when the maintainer asks. |

## What the first real merge did (upstream `69d0640f47`, base `231d7adab`)

Upstream changed 249 commits and the fork 206 since the old base, so 207 files conflicted.
The result is a merge commit whose second parent is upstream. From now on `git merge
upstream/main` shows only what upstream did after that point.

- **Applied as upstream wrote it:** every file only upstream touched, and every conflict
  that the policy table above does not hold back. 1,162 of the 1,488 files upstream added
  are in the tree.
- **Kept as the fork's, whole file:** `docs/upstream-sync/fork-kept-files.txt`. 320 files,
  about 50,000 upstream lines. This is the real porting backlog: git will not offer those
  lines again, because the merge base now contains them. Work through the list top-down;
  the biggest entries are the cloud runners, the typeahead and the desktop boot.
- **Held back by dependency:** `docs/upstream-sync/upstream-only-held-back.txt`. Files only
  upstream changed that are not at upstream's version here, because they need a feature
  this fork has not imported (most of them are frontend files). Safe to take once that
  feature lands.
- **Not carried at all:** `docs/upstream-sync/not-imported.txt`, 326 files, mostly the
  voice redesign, the chat-store re-architecture and their tests.
- **Moves adopted so there is one copy:** the desktop log lives in
  `dodaios/desktop_shell/desktop_log.py` (the fork's quieter HTTP loggers moved with it,
  and `dodaios/ui/desktop_log.py` is upstream's shim), and `dodaios/agentic_ide/session.py`
  is upstream's file with the fork's binary lookup (`official_resolver`) and its Windows
  shim command-prefix code re-applied, so `pane_state.py` is used rather than duplicated.
- **Features imported whole:** the Agentic IDE view (Chat or Grid) that decides where a
  new coding agent opens: `PUT /api/agentic-ide/ide-view`, `default_spawn_mode`, the
  `creation_claims` change and the frontend report in `openCodingThread`.
- **Where two copies still live side by side** (identical today; port an upstream edit to
  the copy the fork actually uses): `ui/web/agentic_ide_models.py` next to the fork's
  `ui/web/agentic_ide_routes/models.py`. The update button is one copy now: `TopBar.tsx` is
  a three-way merge that keeps the fork's layout menu, read-aloud badge and emergency stop
  beside upstream's Chat or Grid switch, and the sidebar loads `UpdateButton.tsx` lazily.
- **Assistant name stays the fork's:** upstream fixed the orchestrator's name to "Dodaios"
  (`FIXED_ASSISTANT_NAME`). The fork does not follow it: the assistant's name is still derived
  from the wake phrase (`dodaios/brain/assistant_name.py`, `core/branding.py`,
  `brain/identity.py`, `assistantNameCache.ts` and the sidebar row, the lead name and the
  pet badge). The first merge adopted the fixed name by mistake and a follow-up restored the
  fork's version; the lead doctrine sentence "you are Dodaios" became name-neutral so it does
  not contradict the name directive. When a sync brings an upstream change to one of those
  files or to its tests, keep the fork's name logic and take the rest.
- **Held-back upstream tests:** `docs/upstream-sync/held-back-tests.txt` lists the tests
  that arrived with the merge and cover a feature this fork did not import. `tests/conftest.py`
  skips each entry with a reason (a `module` line skips a whole file before it is imported,
  a `test` line one test), so the file stays byte-identical to upstream and the next merge
  has nothing to reconcile. Port the feature, delete its lines, and the test runs again.
- **Route modules not mounted:** `agent_chat_routes/factory_stream.py`, `agent_chat_routes/
  handoff.py` and `agent_chat_switch_routes.py` were left out. The first two need the
  fork's store to grow new methods; the third has no caller in the fork's UI. All three
  are in `not-imported.txt`.
- **Tests:** where upstream's test covers a screen the fork redesigned the other way, the
  fork's test stays and only the changed expectations follow upstream (Plugins modal,
  Gemini access auto-save, apex-domain link icons, default search engine). Upstream tests
  of features not imported were removed: node chat, retained workspace grid switching,
  the debug tab, thread handoff, selection quotes, IDE live refresh and switch
  smoothness, charter, the commit-isolation case in the folder view tests, the nine
  busy-thread tests in `tests/contract/test_workspace_chat_threads.py` (prompt queue,
  image forwarding through the ACP runtime, direct steer) and the retired-plugin credential
  test, which asserts that hubspot, meta, outlook and home_assistant are gone while the
  fork keeps them. The DCR discovery canary asserts a subset instead of an exact set for
  the same reason, and the review-pool preview-isolation test went with the CI preview
  isolation upstream added.
- **Baselines:** the ratchet baselines were regenerated with `--update --allow-increase`
  (the duplicate-lines total rose because of the files above), and the layer baseline got
  the two wake-engine edges by hand. `devin-pytest*/` test output had been committed; it
  is untracked and ignored now.

## Merge of upstream `b64e264bec` (v7.3.1, base `e3317e9982`)

65 upstream commits. Every file they touched is at upstream's version or a merge of both
sides, except the points below. The same pass settled much of the older backlog, because the
new screens call code that earlier merges had held back: `not-imported.txt` went from 265
files to 89, `fork-kept-files.txt` from 320 to 187 and `upstream-only-held-back.txt`
from 277 to 62.

- **Usage-limit resume stays the fork's.** `limit_resume.py`, its card and the account switch
  are the fork's. Upstream's scheduler (`turnLimit.ts`, `LimitResume.tsx`,
  `resume_after_limit`, `/accounts/limit-resume`, the `usage_limit` field on a finished turn)
  is not activated: two schedulers would answer the same limit.
- **Opening a path:** `platform/open_path.py` and `/api/settings/resolve-path` are upstream's.
  With `roots=None` the fork opens any existing local path; upstream's approved-folder
  restriction (`_folder_guard`, `lead_files.py`, `folder_view.py`) stays out.
- **Speed tiers:** a cached catalog never grants a paid speed. `/api/agent-chat/speeds` checks
  the signed-in plan, the turn checks it again before launch, and a runner that declines stops
  the turn. Devin picks its tier through its own protocol and is exempt
  (`speed_access.OWN_TIER_RUNNERS`).
- **Local models in coding threads:** the Ollama seats of the catalog now launch, always local
  and at standard speed, and start in the "ask" permission mode.
- **Chat history, sub-agent discovery, the file tab, the composer and the dictation bar** are
  upstream's, with the fork's Markdown preview and split view, HTML preview, armed handover
  banner, team lock and Devin install offer kept. The fork's own tail paging is gone from the
  UI; the session route still accepts `before_seq`.
- **Thread titles:** Dodaios names coding threads in the fork, and only the list route knows
  that title. Snapshots and `PATCH` replies therefore leave `cli_title` out, which tells
  `mergeSessionRow` to keep the row's title. Do not add upstream's `_decorate_session_title`
  calls there: they would bring the opening message back as the title.
- **Home chat stays `ChatStage` / `AssistantChat`.** Upstream's `dodaiosChat/` tree and pet
  acts are not used; My Pets keeps its own sheets.
- **The Antigravity CLI stays in print mode.** Upstream drives it over ACP; the fork's limit
  detection and model fallback read the print stream.
- **Dictation keeps the fork's pipeline.** The WebSocket accepts `cancel` and discards the
  recording. Upstream's delivery receipts and level history need its audio stack.
- **Grok voice stays the fork's engine**, which falls back to another keyed voice. Upstream's
  reports the provider's status code to read-aloud instead, so its two tests are held back.
- **`test_bcp47_map`'s `_voice_bcp47` test is held back** with the voice stack; the fork keeps its own announcement pipeline and a full French catalog.
- **Voice call follow-up works again:** `voice_continuation.py` had arrived without the
  constant and the board method it needs, so it failed on import.
- **Sidebar:** the fork's rail with the thread list, plus upstream's Code Review entry.

## Merge of upstream `c21a2dac52` (v7.4.0, base `b64e264bec`)

Nine upstream commits, all taken.

- **The bundled wake detector is in the tree and wired.** `dodaios_provider.py`,
  `playback_reference.py`, `macos_output.py`, `core/wake_model.py`, the model and
  `scripts/wake/` follow upstream. Upstream supports only the word "Dodaios", the fork any
  phrase, so `resolve_wake_plan` picks this engine when the phrase is exactly "Dodaios" and
  leaves every other phrase on Vosk, a custom model or Whisper. Keep that on later merges:
  upstream's `wake_constants.py`, `wake_phrase.py` and pipeline wiring would remove the choice.
- **Fork edits to those files:** the provider imports `DODAIOS_WAKE_PHRASE` and
  `DODAIOS_WAKE_THRESHOLD` (the fork's `DEFAULT_WAKE_PHRASE` is empty), and
  `offline_smoke.py` no longer asserts that the other wake engines are absent.
- **Wake docs:** `docs/local-wakeword/RESEARCH-AND-DESIGN.md` is upstream's page about the
  detector. The fork's older research moved to `LIGHTWEIGHT-WAKE-HISTORY.md`.

## Merge of upstream `d75cd1c527` (post-v7.4.0, base `c21a2dac52`)

Fourteen upstream commits after v7.4.0 (through `#2767`), merged with a real two-parent
merge commit preserving the fork's policy boundaries.

- **Adopted:** unified composer menus for `/`, `@`, and actions (`#2752`), redacted run
  summary export for threads and teams (`#2765`), one-click offline playground repo
  (`#2757`), adding a subscription from the IDE side panel (`#2754`), safe default
  approval modes across chats and coding threads (`#2758`, including `devin-cloud-cli`),
  streamlined onboarding detecting all 10 coding CLIs (`#2759`), opening the browser
  immediately on plugin Connect (`#2730`), verified review screenshot restoration in
  coding threads (`#2761`, combined with the fork's `allow_worktrees` and `before_seq`
  pagination), removing the command-count bar under turns (`#2712`), starring newly
  released models (`#2753`), WinGet/Homebrew manifest generators (`#2755`), macOS
  Dock/signing fixes (`#2729`, `#2756`), and 2026-12-28 documentation cleanup (`#2760`,
  `#2767`).
- **Held back:** `readme-i18n-sync` gate entry in `scripts/ci/run_gates.py` (script kept
  in tree for future syncs) and its live-repo parity test in `held-back-tests.txt`,
  because the fork keeps its own `README.md` and `docs/i18n/README.*.md` until the
  maintainer asks to update them.
- **Kept as the fork's:** `README.md` + `docs/i18n/README.*.md`, `docs/pets.md`
  (multi-pet + `jarvis-motion/1`), `docs/mobile-companion.md` (HttpOnly cookie +
  `mobile_decisions_v1` + PR #162), custom wake-word docs (`USER-GUIDE-WAKE-WORD.md`,
  `CUSTOM-WAKE-WORD-DESIGN.md`, `wake-vosk-kws-confirm.md`), `audio-and-wake-word.md`,
  `first-run-setup.md`, `docs/os-parity.md` `DODAIOS_DATA_DIR` row, `AGENTS.md`
  `docs/backlog/AGENTS.md` pointer, `pyproject.toml` `jarvis-review-gc`/
  `jarvis-review-eval` scripts, `ChatStage.tsx` providers/topics/turn actions (dropping
  removed `<ActivitySession.Provider>`), `threads.py` title and pagination rules (no
  `_decorate_session_title`), `agentChat.ts` `passDevinGates` alongside
  `noteCatalogModels`/`noteOfferedModels`, `DodaiosComposer.tsx` kept deleted
  (`not-imported.txt`), and all 10 locale JSONs + `external-licenses/inventory.json`
  3-way merged by key (preserving `sentinel-ring` and fork mobile/voice/subtitle keys).

## Merge of upstream `2061804a44` (v7.4.1 + pre-v8.0.0, base `d75cd1c527`)

Sixty upstream commits (2026-12-29 through 2027-01-01, through `#2826`), merged with a real
two-parent merge commit preserving the fork's policy boundaries.

- **Adopted:** VS Code TextMate colors from the first visible frame (`#2823`), project coding
  chats beside any IDE layout (`#2824`, `ProjectChat.tsx`), integrated shell visibility and
  focus fixes (`#2822`, `#2825`), chat groups in the sidebar and app control for every coding
  agent (`#2777`), coding-agent sub-threads (`#2775`), coding-agent voice mode (`#2776`),
  `$ship` and skills grouping (`#2731`), coding provider picker and disabled-provider hiding
  (`#2438`), all subscriptions in the side panel (`#2768`), safety and caller-identity
  hardening (`#2736`, `#2802`), Folio updates (`#2419`-`#2431`), macOS keychain/install fixes
  (`#2799`, `#2818`), `openai<3` upper bound (`#2783`), Pillow advisory ignore (`#2788`),
  and upstream test-suite speedups.
- **Accepted upstream removals (`#2780` & dead `#2787` backend):** removed unused Hermes and
  OpenClaw agent runtimes (keeping `dodaios/agent_runtimes/acp.py` for Antigravity and Devin
  and preserving load-bearing `openclaw` strings), retired `team_lead.py` and its tests
  (`#2790`), and removed zero-caller dead routes (`dodaios.agents`, `dodaios.runs`,
  `dodaios.preview`, `missions_ws_routes`, `sub_agents_routes`, `browser_embed`).
- **Kept as the fork's / restored from `#2787` & `#2439`:** `README.md`, `CHANGELOG.md`,
  `AGENTS.md` (`docs/adr/`, `docs/backlog/AGENTS.md`), `pyproject.toml` (`openwakeword`,
  `vosk`, `jarvis-review-gc`, `jarvis-review-eval`), `requirements.txt` & `uv.lock`,
  My Pets (`dodaios/ui/pets/store.py`, `CreatePetDialog`, `AssistantPetBadge`,
  `OverlayTaskbarGroup` and its hooks/controls), `NavRail` / `SidebarMenu` / `railNotices`,
  `LayoutMenuButton`, `openPaneSession`, `deriveAssistantName`, `wakeEngines`, `ChatsView`,
  `AgentAccountsPanel` / `AntigravitySubscriptionCard` / `tierShared`, `FactoryView` (without
  `AlpineBase`) and its `factory/line/*` & `factory/world/*` modules, `dodaios/core/review/*`,
  `dodaios/board/sync.py`, `dodaios/screen_context/last_frame.py`, `dodaios/society/meetings.py`
  (for `shared_meetings.py`), BL-010 multi-speaker memory/mobile/voice stack, BL-011 phone room
  location, Telegram owner-only fail-closed checks, Home Assistant connector, Antigravity print
  mode, Devin bypass/gates/telemetry, `limit_resume.py` single scheduler, `threads.py` title
  rules, `store.py` mixins, and all 15 locale JSONs 3-way merged by key (preserving fork
  wording and keys deleted by `#2787` that fork components still use).

## What is not imported

`docs/upstream-sync/not-imported.txt` lists every file upstream added that this fork does
not have. Port by feature, not by file, and delete a line once its feature lands.

Features still open, grouped by the reason they were held back:

- **Chat store re-architecture:** `AgentChatStore` keeps the fork's own class and event
  methods. Upstream's handoff, search, reviews and selection modules are in the tree.
- **Voice:** live call card, `google_call_*`, the dictation
  responsiveness changes.
- **Boot:** the non-blocking bar writer and the desktop host's parallel start.
- **Other:** the QA harness, the file-access roots restriction on local
  paths, and the frontend views the fork rewrote.

## Incremental ports after the first merge

- **Chat blob offload:** large tool output now uses upstream's compressed,
  content-addressed blob files with a resumable boot-queue migration. The integration is
  fork-native: `AgentChatStore` keeps its own event methods, `store_blob.py` carries the
  hydration/page helpers, and the thread-PR mixin replaced the identical inline copy so
  `store.py` stays under the size ratchet. Because the fork has opt-in tool-output
  retention (upstream does not), the migration revalidates a row inside the writer lock
  before replacing it, and retention removes blob references before trimming so the full
  text cannot reappear. `test_review_lookup_finds_a_pull_request_inside_an_offloaded_result`
  stays held back with the separate `store_reviews` / `code_review_routes` feature.

- **Chat store read pool:** reads no longer wait on the writer or each other. Short
  lookups use the `SessionReader` pool, transcript reads the new `HistoryReader` pool,
  and `append_event` counts sequence numbers in memory instead of a `MAX(seq)` query per
  event. The port keeps the fork's own mixins: remote-turn reads moved to the pool inside
  `remote_turns_store.py`, and `reopen_restarted_turn`/`delete_session` drop the counters
  they invalidate. `list_events_matching` landed with corruption-degrading decodes; the
  history reader's archive/preload helpers (`recent`, `preload`, `assistant_texts`) stay
  with the voice-history and handoff increments that use them.

- **Coding-agent telemetry parity:** CLI streams, ACP runtimes and API turns now
  publish live usage and single-step context readings through a shared capability
  contract. Local session readers recover readings when a thread reopens. The
  runner driver starts the existing usage watcher, and gateway-backed ACP turns
  use a per-turn gateway snapshot. Plain-text estimates stay out of stored cost
  totals; cumulative prompt usage cannot replace a single-step context reading.

## Keeping the gap small

- Land fork work in small files and new modules; every edit to a file upstream also
  changes is a future conflict.
- Prefer a hook or a registry entry over editing an upstream function body.
- Sync often. A weekly merge is a handful of conflicts; a quarterly one is a project.
- When you change upstream-owned behavior on purpose, add a line here saying so.
