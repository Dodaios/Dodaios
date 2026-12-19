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
| Voice, wake word, TTS, realtime | The fork keeps its own stack. Upstream moved to a single wake engine, a live call card and `google_call_*`; that redesign is not imported. |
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

## What is not imported

`docs/upstream-sync/not-imported.txt` lists every file upstream added that this fork does
not have. Port by feature, not by file, and delete a line once its feature lands.

Features still open, grouped by the reason they were held back:

- **Chat store re-architecture:** blob offload, cross-machine handover and the handoff
  store, forked turns, native CLI titles, reply context, progress captions, network
  resume, cloud sync, draft cards and the proactive engine, usage telemetry, search,
  reviews and selection stores.
- **Voice:** single-engine wake word, live call card, `google_call_*`, the dictation
  responsiveness changes.
- **Boot:** lazy feature routes, the non-blocking bar writer, after-paint prefetch.
- **Other:** code-review routes, QA harness, the file-access roots restriction on local
  paths, and the frontend views the fork rewrote.

## Keeping the gap small

- Land fork work in small files and new modules; every edit to a file upstream also
  changes is a future conflict.
- Prefer a hook or a registry entry over editing an upstream function body.
- Sync often. A weekly merge is a handful of conflicts; a quarterly one is a project.
- When you change upstream-owned behavior on purpose, add a line here saying so.
