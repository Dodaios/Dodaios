# Fork ideas: implementation status

Last reviewed: 2026-12-28, against `main` (through PR #162).

This is the working checklist for the fork ideas catalogued in the owner's local
`l.md`. That report is an audit snapshot, not a current implementation tracker.
**Merged** means the cited PR is in `main` and covers the stated idea; it does
not claim a live-device or release acceptance test. **Partial** means some
parts are present and the remaining parts are listed. **Review** means the
specific feature has no sufficient landing evidence yet; inspect the current
implementation before coding or marking it absent. A checked component means
source or merge evidence was found, not that hardware or external services
were tested.

## Lots 1–10

| Lot | Status | Landing evidence |
| --- | --- | --- |
| 1 | Merged | PR #56: Society busy retry, Wake-on-LAN, API-key autofill guard |
| 2 | Merged | PR #59: local semantic wiki, exact identifier recall, expiry review |
| 3 | Merged | PR #61: IDE Git workflow, type diagnostics, path guards, bundle freshness |
| 4 | Merged | PR #62: model modes, paid fallback guard, warm ACP pool, fan-out, skill ledger |
| 5 | Merged | PR #63: chat topics, final-only view, global STOP, attachment grounding |
| 6 | Merged | PR #60: echo latency, accented wake names, telephony cleanup, local clock, sentence TTS |
| 7 | Merged | PR #64: faster computer-use launch, stop card, passkeys, shader pets |
| 8 (8.1–8.5) | Merged | PR #67: worker authorization, administrative edge guard, credential/path/parser guards, Windows restart, OpenRouter privacy/fallback |
| 9 (9.1–9.5) | Merged | PR #65: task dependencies, capacity checkpoints, prompt cache stability, bounded meetings, durable Society delivery |
| 10 (10.1–10.4) | Merged | PR #66: STOP tickets, false-save guard, chat UX, operations supervisor |

## Lots 11–14, by idea

| Idea | Status | Evidence in `main` and current branch | Next check or remaining work |
| --- | --- | --- | --- |
| 11.1 Phone companion | Merged | PR #69: paired mobile chat. PR #85: read-only reminders and monthly spend. PR #162 added crash-safe per-device resumable file transfers (`dodaios/mobile/transfers.py`, HTTP `Range`, SHA-256) and remote brain/model switching behind opt-in desktop-granted capabilities (`dodaios/ui/web/mobile_extended_routes.py`, `files.transfer`, `brain.switch`, off-edge per ADR-0045). | Live phone acceptance over LAN/HTTPS remains open. |
| 11.2 Push and timed approval | Merged | PR #69: presence-aware Web Push and timed approve-always. | Live phone delivery was not established by the merge evidence. |
| 11.3 Mobile voice and responsive shell | Partial | In `main`, `mobile_routes.py` and `mobile/app.ts` provide voice notes and playback; PR #92 added `MobileNavDrawer`, and PR #156 added 16px mobile inputs and two-tap Restart confirmation. | Physical iPhone/Android acceptance remains open. |
| 12.1 Local TTS choices | Partial | In `main`, PR #68 added Piper voices, PRs #84/#91 added Kokoro support and speaker tests, Pocket TTS is selectable in `LocalVoicePanel`, and PR #156 added Piper DSP config and `piper-custom/` discovery. | Live Kokoro playback awaits local model weights; DSP still needs runtime listening acceptance. |
| 12.2 Live call voice and looks | Merged | PR #161 added opt-in `[tts] speak_calls` (`dodaios/live/voice_swap.py` + `GET/PUT /api/settings/tts-speak-calls`), opt-in `CallOrbStage` orb-only call view (`store/callView.ts`), toggles in **Settings → Language & app** (`CallBehaviorRows.tsx`), and the built-in `sentinel-ring` look pack (`dodaios/looks/builtin/sentinel-ring/`). | Live audio call acceptance and optional Win32 desktop-overlay Sentinel Ring renderer remain separate. |
| 12.3 Capture and language ergonomics | Partial | In `main`, mic cancel cleanup, STT preview/final, Vosk OOV fallback, Hold-to-Talk, mic picker and key-free weather are present; PR #156 added separate subtitle language and a sequential spoken-command queue with STOP checks. | Provider-backed subtitle translation and hardware microphone acceptance remain open. |
| 13.1 Navigation oracle | Merged | PR #158: `dodaios/cu/navigation_oracle.py`, per-mission `local_only` hard-block (`JARVIS_CU_LOCAL_ONLY` / `ctx.local_only`), bounded deep UI-tree lookup + UIA evidence in `click_element.py`, and structured per-step diagnostics in `engine.py`/`loop_steps.py`. | Live native computer-use run acceptance remains separate from merge status. |
| 13.2 Browser and desktop safeguards | Merged | PR #159 added UI prompt-injection sanitization, Windows black-frame recovery, Chromium/Brave/Edge profiles, and cross-monitor window movement. PR #160 added OAuth-free `media_control` tool, query-targeted `media_session`, ordinary YouTube fast-path, and unified `plan_music_reroute` across `ToolUseLoop`/`LiveTools`/`RealtimeToolBridge`. | Live desktop and OS media acceptance remain open; heavy local OmniParser skipped due to hardware limits. |
| 13.3 Voice fast route and local model readiness | Partial | PR #83: direct Git status and workspace-list voice routes. | Local Ollama readiness/RAM-guard work skipped by owner decision (local machine cannot run Ollama). |
| 14.1 Command center and work ledger | Merged | PR #70; command center and `ops/work_ledger.py` are in `main`. | Live workflow acceptance remains separate from merge status. |
| 14.2 Controlled memory and import | Merged | PR #70; project memory sync and import are in `main`. | Live external-vault acceptance remains separate from merge status. |
| 14.3 Providers, CI and extras | Partial | Audited in `main`: DeepSeek (`dodaios/plugins/brain/deepseek.py`), OmniRoute (`dodaios/plugins/brain/omniroute.py`), MCP session auto-recovery (`dodaios/mcp/client.py`), stale-bundle rebuild (`dodaios/core/main_follow.py`), grouped-import selection (`scripts/ci/select_tests.py`), `dodaios/core/product_profile.py`, `public_fact_gate.py`, offline backtesting (PR #71), backend catalogs `fr`/`it`/`ru`/`tr`/`ja` (PRs #74/#89), and complete European Portuguese `pt-PT` (`dodaios/i18n/locales.py` plus 15 frontend dictionaries enforced by `pt-locale-parity.test.ts`). | Built-in Canvas LMS plugin blocked under `docs/marketplace/browser-auth-standard.md` and `scripts/ci/check_plugin_auth_contract.py` (requires per-institution admin OAuth Developer Keys and live-account E2E PASS; individual users can use `dodaios/marketplace/custom_connector.py`). |

### Remaining fork-idea checks

- [ ] 11.1: resumable per-device file transfers and remote brain/model switching
  merged in PR #162 behind opt-in desktop-only capabilities
  (`files.transfer`, `brain.switch`); live phone acceptance over LAN/HTTPS
  remains open.
- [ ] 11.3: verify the mobile voice flow, 16px iOS input sizing and two-tap
  restart on a real phone (drawer PR #92; 16px rule and two-tap restart merged
  in PR #156 with browser proof).
- [ ] 12.1: validate live Kokoro audio playback once the Kokoro weights are
  downloaded locally (Pocket selection is in `main`; Piper custom voices and
  pure-NumPy DSP merged in PR #156).
- [ ] 12.2: merged in PR #161 with offline unit tests and isolated browser
  proof; live voice-call audio acceptance and optional desktop-overlay renderer
  remain open.
- [ ] 12.3: mic cancel cleanup, STT preview/final and Vosk OOV fallback audited;
  separate subtitle language selection and multi-command spoken queue merged in
  PR #156, pending hardware microphone and provider-backed translation acceptance.
- [ ] 13.1: merged in PR #158 with offline unit tests; live native
  computer-use acceptance remains open.
- [ ] 13.2: Wave 1 safeguards merged in PR #159 and Part 2 (`media_control`,
  query-targeted `media_session`, unified YouTube/media rerouting) merged in
  PR #160; live desktop and OS media acceptance remain open.
- [x] 13.3: Git status and workspace-list voice fast routes merged in PR #83;
  local Ollama readiness/RAM-guard work skipped by owner decision.
- [x] 14.3: audited core items and confirmed European Portuguese (`pt-PT`)
  parity is already complete in `main`; optional built-in Canvas LMS plugin is
  externally blocked under `docs/marketplace/browser-auth-standard.md` and
  `scripts/ci/check_plugin_auth_contract.py` (custom API connectors remain
  available in `dodaios/marketplace/custom_connector.py`).

## Separate upstream reconciliation

These are not part of the 26 numbered ideas above. Track them independently
from the fork audit so an upstream merge commit is not mistaken for an imported
feature. `docs/upstream-sync.md` records the held-back files and tests.

- [x] Responsiveness changes from upstream #2599/#2581: landed across PRs
  #94–#98, #103 and #123; remaining held-back items tracked in
  `docs/upstream-sync.md` (synced through v7.4.0 in PR #151).
- [x] Prompt rail from upstream #2523: landed in PR #93 (`devin/prompt-rail-2523`).
- [ ] Canopy runtime: source is in the tree, but there is no mounted product
  surface while its external installer is unavailable.

## Next audit order

All implementable code waves for Lots 1–14 are complete in `main` (through PR #162).

1. Close hardware/download/live-service acceptance checks across 11.1 (real
   phone), 11.3 (real phone), 12.1 (downloaded Kokoro model playback), 12.2
   (live audio call), 12.3 (hardware microphone and provider-backed
   translation), and 13.1/13.2 (live desktop/media runs).

Update a row only with a merged PR, a cited source check, or a concrete
runtime observation. Split a partial row when its subfeatures need separate
implementation or acceptance work.
