# Idea backlog

The owner's ideas, top entry first. Statuses and rules: [AGENTS.md](AGENTS.md).
Statuses: `Idea` → `SDD done` → `Implemented`.

<!-- Copy for a new entry, at the position that matches its priority:

## BL-NNN · Short title

- Status: Idea
- Slug: (set at specify)
- Added: YYYY-MM-DD
- Updated: YYYY-MM-DD
- PR: none
- Idea: what the owner wants and why, in a few sentences.
- Skipped stages: none
- Log:
  - YYYY-MM-DD: added.
-->

## BL-001 · Show Grok usage limits like the other agents

- Status: Implemented
- Slug: grok-usage-limits
- Added: 2026-12-19
- Updated: 2026-12-26
- PR: #135
- Idea: The owner cannot see the Grok agent's limits. Show its usage limits the same
  way every other agent shows them. Starting point: `_grok_build_usage` in
  `dodaios/agent_usage.py` reports that Grok Build 2 does not share its plan usage yet.
- Skipped stages: clarify (route quick, S), ux-flows (no UI), data-model (no schema change), api (no API change), screens (no UI)
- Log:
  - 2026-12-19: added.
  - 2026-12-26: selected next; installed CLI 2.0.21 documents a read-only JSON plan-usage command, but the local query returned no payload. Contract validation remains open.
  - 2026-12-26: `grok usage --json` (CLI 2.0.21, unified login) now returns `status`, `plan`, `period`, `usedPercent`, `resetsAt`, `payAsYouGo` and `partialFailure`; it starts Grok's background service on demand. Sizing signals: 1 PR, ~1 week, no new module/API/migration, no breaking change.
  - 2026-12-26: SDD artifacts (spec.md, sad.md, tasks.json, tasks/) and Grok CLI usage reader implemented with unit tests on PR #135.
  - 2026-12-26: PR #135 merged (532884dfd7), local main fast-forwarded, Dodaios restarted, and live /api/agent-accounts/usage?refresh=true confirmed grok-build:default status=ok (plan Free, 70.5%, resets 2027-01-13T02:50:57Z); flipped to Implemented.

## BL-002 · Usage resets for Claude, as Codex has

- Status: Idea
- Slug: (set at specify)
- Added: 2026-12-19
- Updated: 2026-12-27
- PR: none
- Idea: Give Claude the same usage reset that Codex has. Starting point:
  `dodaios/agent_resets.py` redeems Codex resets through its app-server protocol and
  sends Claude only to a browser page; the spec must find a verified reset contract.
- Skipped stages: none
- Log:
  - 2026-12-19: added.
  - 2026-12-27: investigated read-only against installed CLI 2.1.358 and live usage endpoint; `agent_resets._claude` already reads reset inventory when eligible and hands off to `https://claude.ai/settings/usage`, while live API returned `eligible: false, ineligible_reason: "surface"` and the CLI exposes no verified redemption RPC/subcommand. Blocked on an official provider contract.

## BL-003 · Usage resets for Antigravity, as Codex has

- Status: Idea
- Slug: (set at specify)
- Added: 2026-12-19
- Updated: 2026-12-27
- PR: none
- Idea: Give Antigravity the same usage reset that Codex has. Starting point:
  `dodaios/agent_resets.py`, which has no Antigravity entry today.
- Skipped stages: none
- Log:
  - 2026-12-19: added.
  - 2026-12-27: investigated read-only against installed `agy 1.6.4` (`agy --help`, `agy usage --json`); Antigravity exposes quota buckets only (`gemini-weekly`, `gemini-5h`, `3p-weekly`, `3p-5h`) and has no banked/earned reset feature (exhausted bucket states only automatic refresh, AI credits, or tier upgrade). Blocked unless the provider introduces a reset mechanism.

## BL-004 · Make the Devin usage limit useful

- Status: Implemented
- Slug: devin-usage-limits
- Added: 2026-12-19
- Updated: 2026-12-31
- PR: #177
- Idea: The Devin limit display is of almost no use today. It does not show the
  accumulated value of its second limit, and it does not show when the owner has run
  out of quota. Show both limits with their totals and a clear quota-exceeded state.
  Starting point: the Devin section of `dodaios/agent_usage.py`.
- Skipped stages: clarify (route quick, S), ux-flows (reuses existing usage meters and thread chip), sequences (no new cross-component flow), data-model (no schema change), api (no API change), screens (reuses existing subscription and thread popover layouts)
- Log:
  - 2026-12-19: added.
  - 2026-12-27: inspected live `GetUserStatus` protobuf and `PlanStatus` schema; found proto3 zero-omission hiding exhausted quotas, unlabeled daily window, missing ACU/dollar total windows, and `headlineWindow` masking 100% daily limits behind weekly. SDD artifacts (`spec.md`, `sad.md`, `tasks.json`, `tasks/`), backend/frontend fixes, translations, and unit tests implemented for review.
  - 2026-12-31: flipped to Implemented by the owner's decision. The fix was already on `main`; the owner restarted Dodaios at 15:13 on `main` 55b78c96a6, and the running app's `/api/agent-accounts/usage` reports both Devin windows, with an exhausted weekly window at 100% and `critical`. `review` and `ship` were not run as separate stages.

## BL-005 · Configurable number of split thread columns

- Status: Implemented
- Slug: split-thread-columns
- Added: 2026-12-19
- Updated: 2026-12-27
- PR: #146
- Idea: Split view stops at four windows. The owner has an ultrawide screen and can
  follow more, so the limit should be a setting. Starting point: `MAX_THREAD_COLUMNS`
  in `dodaios/ui/web/frontend/src/store/ideThreads.ts`.
- Skipped stages: clarify (route quick, S), ux-flows (one row in an existing settings card), sequences (no cross-component flow), data-model (no schema change), api (no API change), screens (one row in an existing settings card)
- Log:
  - 2026-12-19: added.
  - 2026-12-27: SDD artifacts (spec.md, sad.md, tasks.json, tasks/) written; a limit of 2 to 8 columns under Settings implemented for review.
  - 2026-12-27: PR #146 merged (aeaeb1bc3a), local main fast-forwarded, frontend rebuilt, and the owner confirmed 2-8 split columns working after restarting Dodaios; flipped to Implemented.

## BL-006 · Custom "Nelson" hooded-laptop pixel-art pet

- Status: Implemented
- Slug: nelson-custom-pet
- Added: 2026-12-27
- Updated: 2026-12-27
- PR: #141, #143, #144
- Idea: Create a custom animated pixel-art pet named Nelson for the owner, using an
  original sprite inspired by the owner's reference image (a small chibi monochrome
  hooded figure with round white eyes sitting at a glowing cyan laptop with rising
  sparkles). Ship it in the `jarvis-pet/1` format (`pet.json` + `sheet.png` covering
  the standard pet states in `docs/pets.md`) so it can be selected as the active
  assistant pet under Settings -> My Pets.
- Skipped stages: clarify (route quick, S), ux-flows (reuses Settings -> My Pets), data-model (no schema change), api (no API change), screens (reuses Settings -> My Pets)
- Log:
  - 2026-12-27: added from owner's reference screenshots (PR #141).
  - 2026-12-27: SDD artifacts (spec.md, sad.md, tasks.json, tasks/) and built-in Nelson procedural pixel-art pet (10 states + 6 acts) implemented for review.
  - 2026-12-27: PRs #143 and #144 merged (ab42e3bb53, d23057a001), local main fast-forwarded, bundle rebuilt, and the owner confirmed Nelson animated in the running app; flipped to Implemented.

## BL-007 · Sidebar thread filters

- Status: Implemented
- Slug: sidebar-thread-filters
- Added: 2026-12-29
- Updated: 2026-12-31
- PR: #177
- Idea: The unified sidebar's project/thread list becomes hard to scan as active
  conversations accumulate. Add filters for the threads shown there: in-progress
  work, flagged threads (using the existing thread-flag kinds), and additional
  high-value states chosen in the spec, such as waiting on the owner, needing
  attention, or recently active. The owner wants to narrow the list quickly
  without losing sight of work that still needs action. Starting points:
  `dodaios/ui/web/frontend/src/components/layout/Sidebar.tsx`,
  `dodaios/ui/web/frontend/src/components/agentic/threads/ThreadFlags.tsx`, and
  the thread running/waiting state in `dodaios/agentic_ide/chat_threads.py`.
- Skipped stages: clarify (route quick, S), data-model (no schema change; client-side localStorage only), api (no API change; reuses existing session and flag state)
- Log:
  - 2026-12-29: added from the owner's sidebar screenshot and request.
  - 2026-12-29: SDD artifacts (`spec.md`, `ux-flows.md`, `sad.md` with §6 sequences, `screens.md`, `tasks.json`, `tasks/`), sidebar filter store/model/UI, 5-locale translations, and unit/component tests implemented for review.
  - 2026-12-31: flipped to Implemented by the owner's decision. The owner restarted Dodaios at 15:13 on `main` 55b78c96a6; the running app answers and serves bundle `index-CbRmoXHK.js`, which contains the sidebar filter control ("Filter threads"). `review` and `ship` were not run as separate stages.

## BL-008 · Preserve bypass mode when failover switches to Devin

- Status: Implemented
- Slug: limit-resume-provider-picker
- Added: 2026-12-30
- Updated: 2026-12-31
- PR: #172, #177
- Idea: When a provider quota is exhausted and the owner chooses to switch to Devin,
  the replacement session starts in Code mode even though Bypass mode was selected.
  Fix the failover handoff so the selected permission mode survives the provider
  switch, and add regression tests for the exhausted-quota → choose Devin → resume
  path so this does not happen again.
- Skipped stages: clarify (route quick, XS), ux-flows (no UI), sequences (extends the existing provider-switch handoff), data-model (no schema change), api (no API change), screens (no UI)
- Log:
  - 2026-12-30: added.
  - 2026-12-31: implemented inside the existing `limit-resume-provider-picker` SDD artifacts by extending AC-10, mapping and persisting the selected permission mode before failover continuation, and adding regression coverage; PR #172 merged with the owner's explicit waiver of unavailable fork CI/CD. `Implemented` still requires restart and live confirmation.
  - 2026-12-31: flipped to Implemented by the owner's decision. The owner restarted Dodaios at 15:13 on `main` 55b78c96a6 (contains #172); after the restart, this thread's Bypass mode survived two quota failovers (Claude to Antigravity and back). The Devin target itself was not re-exercised live. `review` and `ship` were not run as separate stages.

## BL-009 · Reduce false-positive person detections

- Status: Implemented
- Slug: none (work lives in the smart-home repository)
- Added: 2026-12-31
- Updated: 2026-12-31
- PR: GVRO2/smart-home#45
- Idea: Improve camera person identification so trash and other non-human objects
  are not recorded as people. The owner's 2026-12-31 garage-camera screenshot of
  the "People who passed" view shows repeated cards labeled "Person" for stationary
  trash or objects, polluting the people history. Tighten the detector/tracker or
  add a confirmation/filtering stage, and cover the failure with regression tests
  or golden samples so these objects are not labeled as people again.
- Skipped stages: every SDD stage, by the owner's decision: the change is Frigate
  configuration and a regression test in the smart-home repository, with no Dodaios
  code. This is an owner override, not the N/A rule of the size matrix.
- Log:
  - 2026-12-31: added from the owner's garage-camera screenshot and report.
  - 2026-12-31: all 201 garage `person` events were labelled (193 real, 1 undecidable,
    7 false). Frigate now rejects thin and oversized `person` boxes on `garagem`
    (`min_ratio: 0.18`, `max_area: 380000`), which removes 4 of the 7 false events
    and no real person; a golden test pins it. Live since 14:41 and merged to the
    smart-home `main` as GVRO2/smart-home#45 with the owner's CI waiver (smart-home
    Actions jobs are not started for billing). Closed as `Implemented` by the owner
    after checking it, skipping the SDD backbone. Left to the owner, outside this
    item: pruning the leaf in front of the camera, and a night check with trash and
    the dog.

## BL-010 · Nelson voice identity, incremental Pilot and native Android companion

- Status: SDD done
- Slug: nelson-voice-pilot-android
- Added: 2026-12-31
- Updated: 2026-12-31
- PR: #176, #178
- Idea: Bring three capabilities inspired by the open-source OpenUltron assistant
  (reference pinned at `codeWithNitish01/OpenUltron@b17508f0b3`) into Dodaios
  without replacing its brain, memory, POAV, voice engine or restricted mobile PWA:
  local opt-in speaker recognition for several consenting household profiles with
  an explicit unknown result; a low-latency desktop Pilot that streams allowlisted
  actions through POAV with fresh approval for risky effects and instant stop; and
  a native Android companion with scoped pairing, voice/chat, deterministic device
  commands and a separately activated accessibility Pilot. Everything is off by
  default; voice identity is a personalization hint, never authority; no paid API,
  mandatory model download or startup regression. XL, three independently
  shippable streams (voice T03-T08, desktop Pilot T09-T14, Android T15-T24).
- Skipped stages: none recorded
- Log:
  - 2026-12-30: a full SDD draft (spec, ux-flows, SAD with 5 ADRs and §6 runtime
    flows, data model with staged migration, OpenAPI contract, screens, threat
    model, 26 tasks in `tasks.json`, test plan) was committed on branch
    `docs/nelson-voice-pilot-android-sdd` (20b0c2b4e9) by an agent working through
    the GitHub connector. Its `validation.md` marks it draft: no clarify pass,
    lint, local checkout, tests or independent review. Not on `main`, no PR.
  - 2026-12-30: branch `feat/nelson-voice-pilot-android-foundation` adds isolated,
    unvalidated primitives on top of the SDD (Pilot protocol, speaker scoring,
    operation receipts, unit tests); not on `main`, no PR.
  - 2026-12-31: added to the backlog. Stays `Idea` until the SDD is reviewed,
    run through `clarify` and lands on `main`.
  - 2026-12-31: draft reviewed against `main` (migration replay, one mermaid
    diagram and OpenAPI lint fixed) and run through `clarify` with the owner:
    8 forks resolved in `spec.md` §8 (a voice match selects that speaker's personal
    memory in the current session; several phones; delivery order foundation,
    voice, Pilot, Android; click approval on the acting device; discard the rest
    of a Pilot stream after each mutation; phone input follows desktop provider
    policy; any speaker can erase their own voice profile; 8 px takeover rule),
    4 deferred with owner and due task. Stays `Idea`: per-speaker memory and
    voice erasure are new scope, so `design`, `data-model` and the later stages
    must be revisited before `SDD done`.
  - 2026-12-31: design revisit for that scope with two more owner answers (an
    unrecognized voice uses no personal memory; erasing a voice keeps the
    speaker's memory for the owner). ADR 0006 adds a nullable subject column to
    the vault and message stores; SAD, data model, staged migration 0002, UX
    flows, screens (SCR-09), threat model, OpenAPI (device list, memory subject
    filter), 27 tasks (new T27) and test plan updated and validated. Every SDD
    stage has now run for the slug, so the status is `SDD done`; four §8
    questions stay deferred to the tasks that need them.
  - 2026-12-31: the owner answered the four deferred questions (identification
    on desktop mic, phone and Pilot voice; release-gate threshold over every
    locale; code-shipped allowlists the owner can only narrow; LAN-only pairing
    with a QR-pinned certificate). Spec, SAD, data model, contract and tasks
    updated; no open §8 question remains. Next: `implement`, starting at T01.

## BL-011 · Show which room each phone is in on the "casa viva" 3D view

- Status: Idea
- Slug: (set at specify)
- Added: 2026-12-31
- Updated: 2026-12-31
- PR: none
- Idea: Use signal strength, or a better method, to find which room of the home a
  phone is in and show it on the "casa viva" 3D view in Home Assistant. For the
  future, not now. The view lives in the owner's smart-home project, not in this
  repository, so most of the work lands there.
- Skipped stages: none
- Log:
  - 2026-12-31: added with the research below. Nothing was bought, installed or built.
  - 2026-12-31, conclusion: room level is feasible, an exact point on the plan is
    not a realistic target. Recommended route: the phone sends a Bluetooth (BLE)
    beacon and one ESP32 per zone listens.
  - 2026-12-31, why not the existing Wi-Fi signal: in 902 recorded readings from one
    phone, the signal moved a median of 10 dB (up to 38 dB) while the phone reported
    being still. That is roughly a factor of two in estimated distance, more than
    the width of the rooms. The access point in use gives only a coarse region.
  - 2026-12-31, options compared:
    - BLE + ESP32: room level. A thesis measured 1.32 m mean error, 25 s mean zone
      change latency and 8% false alarms in a 90 m² home
      (https://webthesis.biblio.polito.it/36562/1/tesi.pdf).
    - Wi-Fi RTT: 1-2 m with three or more compatible access points; needs a custom
      app and has background limits
      (https://developer.android.com/develop/connectivity/wifi/wifi-rtt).
    - UWB: deviation generally under 25 cm with outliers of metres
      (https://arxiv.org/pdf/2303.11220); needs anchors and a custom app, and no
      ready Home Assistant integration was found.
    - Bluetooth Channel Sounding: promising; support on the owner's phone model
      was not confirmed.
    - LD2450 radar: positions up to three people within about 6 m but cannot tell
      who they are; a complement, not a replacement
      (https://esp32.co.uk/ld2410-vs-ld2450-vs-ld2420-vs-rd-03d-best-mmwave-sensor/).
  - 2026-12-31, libraries: Bermuda (https://github.com/agittins/bermuda) first, for
    room and distance; BLE Trilateration (https://github.com/philbert/ble-trilateration)
    as a later phase, for x/y/z and per-room calibration; ESPHome Bluetooth Proxy
    (https://esphome.io/components/bluetooth_proxy/) as the ESP32 firmware.
    ESPresense is the alternative and was reported harder to tune.
  - 2026-12-31, suggested plan: pilot with two dedicated ESP32 boards in two distant
    rooms for a few days, then grow to four zones if the room stays stable. Treat
    open-plan areas as one zone. Do not reuse the existing sensor node, whose
    Wi-Fi shares the radio with Bluetooth. The view needs a new marker that moves
    between rooms and reads "probably in <room>" with a timestamp.
  - 2026-12-31, limits to design for: it locates the phone, not the person; each
    phone owner must agree to be tracked; calibration must be done on site, in
    the rooms the view models.
  - 2026-12-31, open questions: where the pilot runs, and whether spare ESP32 boards
    exist.
