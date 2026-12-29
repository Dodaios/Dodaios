# Proactive Connector Intelligence

Cross-connector proactive intelligence turns connected calendars, mail, chat,
developer workstreams, and local memory into concise, high-signal cards in the
lead conversation without spamming the user or billing metered API keys.

The subsystem lives in `dodaios/proactive/` and integrates with the lead's
existing proactive checks (`dodaios/agent_chat/proactive_checks.py`), Morning
Brief (`dodaios/agent_chat/proactive.py`), desktop chat UI, mobile PWA, and
multi-runner history replay.

## Design Motivation

Naive periodic polling fails users in two opposite ways:

- **Alert fatigue ("chat clutter"):** forwarding every new email, invite, or
  pull-request webhook turns the assistant's conversation into an unfiltered
  notification feed that users mute immediately.
- **Blind spots across silos:** the highest-value interventions are rarely
  visible in a single connector alone — for example, a flight confirmation in
  email that clashes with a calendar meeting, an imminent client meeting with an
  unread pricing email from an attendee, or a stalled deadline facing a booked
  week.

Proactive connector intelligence addresses both by decoupling cheap,
deterministic cross-connector signal detection from an explicit
decision-theoretic gating layer and an optional, strictly fenced language
framing step:

1. **Silence is the default.** Idle polls, promotional messages, automated
   notifications, routine standups without new context, out-of-office days,
   weekends without due items, and quiet hours produce zero interruptions and
   zero model calls.
2. **Zero boot-time work.** Importing `dodaios.proactive` uses lazy exports
   (`__getattr__`) and opens no SQLite connection, reads no keyring, and makes
   no network calls on startup.
3. **Zero metered billing.** Optional natural-language framing routes strictly
   through a connected subscription seat (`seat_write`) and degrades cleanly to
   localized deterministic phrase templates whenever no subscription seat is
   available.
4. **OS parity.** All collection, timing, and interruption modeling work
   identically on Windows, macOS, and headless Linux servers with no desktop
   screen or audio stack.

## Four-Stage Funnel Architecture

Every scan cycle executed by `ProactiveEngine.run_cycle` runs through a bounded
four-stage pipeline backed by a thread-safe SQLite WAL store (`proactive.db`):

```text
  Stage 1: Incremental Read-Only Collection (collectors.py, models.py)
      |  Bounded HTTP / local-store reads + canonical SHA-256 change_epoch
      |  Fast-path short-circuit: unchanged epoch & no ready deferred items -> exit (0 LLM calls)
      v
  Stage 2: Seven Deterministic Cross-Connector Detectors (detectors.py, extract.py)
      |  Pure Python cross-source correlation -> typed InsightCandidate list
      v
  Stage 3: Mathematical Anti-Slop Scoring & Policy Gate (scoring.py, store.py)
      |  Admissibility -> Benefit -> Interruption/Pacing -> Wait Value -> Advantage
      |  Routing: emit_insight | prepare_silent | defer_to_breakpoint | digest_note | silent
      v
  Stage 4: Grounded Framing & Safe Interactive Delivery (framer.py, engine.py)
      |  Localized phrase baseline -> optional fenced subscription-seat polish -> strict JSON validation
      |  Atomic ledger commit (crash-safe dedup) -> chat card + optional desktop/mobile push
```

### Stage 1: Incremental Read-Only Collection

`ConnectorCollector` (`dodaios/proactive/collectors.py`) builds an immutable
`ConnectorSnapshot` with strict per-source timeouts, error isolation, and zero
Node.js or stdio MCP cold spawns:

- **Google Calendar and Gmail:** direct Python HTTP reads via the shared API
  helper, bounded per calendar and message count, automatically tagging
  promotional labels (`CATEGORY_PROMOTIONS`, `CATEGORY_SOCIAL`,
  `CATEGORY_FORUMS`).
- **Outlook Calendar and Mail:** direct Python HTTP reads via
  `ConnectedRestClient` with guaranteed cleanup in `finally`.
- **Slack:** optional bounded read-only message scan.
- **GitHub pull requests:** read-only open PR lookup executed off the event loop
  in `asyncio.to_thread`.
- **Local stores:** vault deadlines, open loops, dated notebook notes,
  life-admin items, contacts, open projects, and active goals read in
  `asyncio.to_thread`.
- **Hosted MCP connectors:** strictly restricted to an explicit in-repo
  allowlist (`_MCP_READ_ONLY_TOOLS`) against already-live tools. Remote
  read-only hint annotations are never trusted.

`compute_change_epoch(snapshot)` hashes the normalized calendar events,
messages, work items, and connected source set into a deterministic SHA-256
digest while ignoring volatile capture timestamps. When `force=False`, the
epoch matches the persisted `last_change_epoch`, no deferred candidates have
reached their breakpoint, and the clock has not crossed into a new morning
open-day window, Stage 1 returns immediately with zero detector or model calls.

### Stage 2: Seven Deterministic Cross-Connector Detectors

All seven detectors in `dodaios/proactive/detectors.py` are pure functions over
`ConnectorSnapshot`, using deterministic zero-LLM text extractors in
`dodaios/proactive/extract.py` (email normalization, bot/header detection,
direct-question detection, non-promotional booking recognition, out-of-office
matching, and explicit ISO/European/relative datetime extraction within
`[-1d, +14d]`).

| # | Detector ID (`topic`) | Inputs & Cross-Source Trigger | Suppression Guards | Safe Follow-Up Options |
|---|---|---|---|---|
| 1 | `open_day_planner` (`calendar`) | Morning window (`from_hour` to `11:30` local), connected calendar with `<= 60m` booked or `>= 180m` continuous free slot, plus `>= 1` unread human message or open work item | Suppressed on OOO/vacation days, weekends without a due-today item, or within 90 minutes of a Morning Brief | Find plans in emails (Tier 1), Draft a plan for today (Tier 1), Block a 2-hour focus slot (Tier 2 prefill) |
| 2 | `imminent_meeting_prep_gap` (`calendar`) | Active opaque multi-attendee meeting starting in `20..90` minutes with unread attendee/topic mail (last 7d), related open work item, or attached document URL (`prep_eligible=True`) | Suppressed for single-person blocks, declined/transparent/OOO events, and recurring routine standups without unread delta or open items | Build meeting prep brief (Tier 1), Summarize attendee context (Tier 1), Draft talking points (Tier 1) |
| 3 | `commitment_calendar_discrepancy` (`calendar`) | Non-promotional booking/travel confirmation or dated commitment (`[-1h, +14d]`) absent from calendar or overlapping another opaque event (`clash` escalates to `high`/`critical`) | Suppressed for promotional deals, non-booking bots, and commitments already matched on calendar by topic overlap within 90 minutes | Resolve calendar clash / Draft calendar event (Tier 1 / Tier 2 prefill), Inspect source details (Tier 1) |
| 4 | `unanswered_high_signal_thread` (`mail`) | Direct message (`direct_to_user=True`, `recipient_count <= 8`) with explicit question/ask from a known contact in `ContactRecord` with no user reply | Suppressed for bots, promotions, unknown senders, replied threads, messages under grace period (`4h` VIP, `18h` non-VIP), or older than 7 days | Draft a concise reply (Tier 2 prefill), Summarize open questions (Tier 1), Remind me tomorrow morning (Tier 2 prefill) |
| 5 | `stalled_goal_silent_blocker` (`deadlines`) | Open goal/deadline/milestone due in `1..7` days with no update for `>= 48h`, no scheduled work block before due date, and either calendar load `>= 65%` or an explicit `blocked_on` dependency | Suppressed when recently updated (`< 48h`), when a matching work block is already on the calendar, or when schedule load is light and unblocked | Reserve a focus slot (Tier 2 prefill), Break into a 20-minute first step (Tier 1), Draft a blocker follow-up (Tier 2 prefill) |
| 6 | `schedule_overload_fragmentation` (`calendar`) | Either (a) two opaque events overlapping `>= 15m` within 48h (`high`/`critical`), or (b) morning/evening lookahead finding a `>= 4.5h` zero-break meeting chain (`<= 5m` gaps) or `>= 6.5h` total meetings with `< 30m` lunch break | Suppressed for declined, all-day, transparent, or OOO events; marathon checks run only in morning (`from_hour..11:30` for today) or evening (`18:00..to_hour` for tomorrow) | Find alternative slots (Tier 1), Draft a reschedule note (Tier 2 prefill), Add a buffer block (Tier 2 prefill) |
| 7 | `dev_workstream_blocker` (`agents`) | Open PR/CI/issue item authored by a human with failing checks, merge conflict, or pending review request stalled `>= 6h` | Suppressed for closed items, bot authors (such as automated dependency bots), healthy checks, and fresh review requests `< 6h` old | Diagnose the failure / Summarize PR for review (Tier 1), Draft a fix plan / review notes (Tier 1) |

## Mathematical Anti-Slop Scoring and Policy Gate

Stage 3 (`dodaios/proactive/scoring.py` and `dodaios/proactive/store.py`)
replaces ad-hoc boolean rules with a bounded expected-value model so every
interruption must justify its attention cost against both staying silent and
waiting for a better moment.

### 1. Hard Admissibility Filter

Before numeric scoring, candidate $c$ at time $t$ must pass the hard
admissibility filter $\mathcal{A}_{\mathrm{adm}}(c, t)$:

- Proactivity level is not `off` and no safety stop-hold (`stop_held`) is active.
- Candidate `topic` is enabled in `ProactiveSettings.topics`.
- Actionability score $A(c) > 0$.
- Category is not explicitly muted (`less_like_this`) and not inside an active
  exponential backoff window (unless `urgency == "critical"`).
- Deduplication state machine (`ProactiveStore.can_reenter`) permits entry:
  - Exact `(fingerprint, material_state_hash)` matches are blocked if already
    active, acted, dismissed, not useful, muted, or expired unchanged; they
    re-enter only after an expired snooze.
  - Changed `material_state_hash` values respect cooldowns (`30m` while active,
    `12h` after `dismissed`, `7d` after `not_useful`) unless urgency escalated
    to `high` or `critical`.
- Daily cap: $B_{\max} = 3$ for `important` and $B_{\max} = 6$ for
  `everything`, with at most one additional `critical` overflow slot per local
  day. Capped non-critical candidates route silently to `digest_note`.
- Quiet hours: outside `[from_hour, to_hour)` (or inside configured
  `notify.quiet_hours`), non-critical candidates defer to wake time
  (`defer_to_breakpoint`), or fall back to `digest_note` if their event occurs
  before wake time.

### 2. Bounded Expected Benefit

For admissible candidates, expected benefit $B(c, t)$ multiplies six bounded
factors:

$$B(c, t) = U_{\mathrm{base}}(c) \cdot T(c, t) \cdot M_{\mathrm{corr}}(c) \cdot A(c) \cdot N(c, t) \cdot S(c)$$

- **Urgency base $U_{\mathrm{base}}(c)$:** `critical = 1.45`, `high = 1.10`,
  `normal = 0.85`, `low = 0.68`.
- **Dual-regime timeliness $T(c, t) \in [0.40, 1.35]$:**
  - *Forward deadline / event regime* (when `event_time_utc` is set, with
    $\tau_h = (t_{\mathrm{event}} - t) / 3600$): peaks at `1.35` for
    $-0.25 \le \tau_h \le 1.5$, decays piecewise linearly across `6h` (`1.10`),
    `48h` (`0.90`), `168h` (`0.75`), down to a floor of `0.55` for distant
    events, and drops to `0.40` once past (`\tau_h < -0.25`).
  - *Backward age / staleness regime* (when `origin_time_utc` is set, with
    $a_h = \max(0, (t - t_{\mathrm{origin}}) / 3600)$): ramps from `0.80` to
    `0.95` over `[0, 4h]`, peaks linearly to `1.20` at `48h`, eases back to
    `1.00` by `120h`, and decays gently to a `0.65` floor thereafter.
  - Defaults to `1.00` when neither anchor applies.
- **Cross-source corroboration $M_{\mathrm{corr}}(c) \in [1.00, 1.45]$:**
  `1` source -> `1.00`, `2` -> `1.22`, `3` -> `1.36`, `>= 4` -> `1.45`.
- **Actionability gate $A(c) \in [0.0, 1.0]$:** bounded candidate actionability;
  candidates with no actionable follow-up options are capped at `0.40`.
- **Recovering novelty $N(c, t) \in [0.45, 1.00]$:** prevents rapid
  back-to-back nudges in the same category while recovering smoothly with time
  constant $\tau_{\mathrm{nov}} = 6\text{h}$:
  $$N(c, t) = 0.45 + 0.55 \cdot \left(1 - e^{-\Delta h_{\mathrm{cat}} / 6.0}\right)$$
- **Personal salience $S(c) \in [0.50, 1.35]$:**
  $S(c) = \mathrm{clip}(1.00 + \sum_i h_i,\; 0.50,\; 1.35)$, capturing VIP
  contacts (`+0.25`), VIP meeting attendees (`+0.20`), hard double-bookings
  (`+0.20`), calendar clashes (`+0.15`), and reciprocal correspondents (`+0.12`).

### 3. OS-Parity Interruption Cost and Daily Budget Pacing

Interruption cost $C_{\mathrm{int}}(t)$ relies exclusively on cross-platform
signals so desktop and headless Linux servers produce identical decisions:

$$C_{\mathrm{int}}(t) = 0.40 \cdot \mathbf{1}_{\mathrm{busy}}(t) + 0.35 \cdot \mathbf{1}_{\mathrm{active\_turn}}(t) + 0.30 \cdot e^{-\Delta m_{\mathrm{global}} / 45.0} + c_{\mathrm{hour}}(h_{\mathrm{local}}(t))$$

where $\mathbf{1}_{\mathrm{busy}}(t)$ detects active opaque calendar blocks,
$\mathbf{1}_{\mathrm{active\_turn}}(t)$ avoids interrupting an in-progress
lead turn, the refractory term decays with $\tau_{\mathrm{ref}} = 45$ minutes
since the last emission across all categories, and $c_{\mathrm{hour}}$ is a
per-local-hour snooze cost learned via EWMA.

Daily budget pacing applies a shadow price $\eta_{\mathrm{pace}}(t)$ whenever
cumulative emissions outpace elapsed waking hours (exempting `critical`
candidates):

$$\eta_{\mathrm{pace}}(t) = 0.22 \cdot \max\left(0,\; \frac{n_{\mathrm{today}}}{B_{\max}} - \frac{h_{\mathrm{elapsed}}}{h_{\mathrm{span}}}\right) + 0.08 \cdot \mathbf{1}_{n_{\mathrm{today}} \ge B_{\max} - 1} + 0.10 \cdot n_{\mathrm{cycle}}$$

### 4. Option Value of Waiting and Expected Intervention Advantage

Let $C_{\mathrm{FP}}$ be the false-positive cost (`0.30` for `important`, `0.18`
for `everything`) and $\theta_{\mathrm{emit}}$ the emission threshold (`0.08`
for `important`, `0.02` for `everything`). Immediate net utility is:

$$U_{\mathrm{now}}(c, t) = p_{\mathrm{LCB}}(c) \cdot B(c, t) - (1 - p_{\mathrm{LCB}}(c)) \cdot C_{\mathrm{FP}} - C_{\mathrm{int}}(t) - \eta_{\mathrm{pace}}(t)$$

The gate evaluates upcoming breakpoints $\mathcal{B}(t)$ within a 120-minute
lookahead horizon: active turn completion (`t + 5m`), the end of the current
contiguous busy meeting chain, and quiet-hours wake time. Discounting wait
duration by $0.96$ per 30 minutes yields the Option Value of Waiting:

$$W(c, t) = \max\left(0,\; \max_{t' \in \mathcal{B}(t)} \left[ 0.96^{(t' - t)/30\mathrm{m}} \cdot U_{\mathrm{later}}(c, t') - U_{\mathrm{now}}(c, t) \right]\right)$$

and the **Expected Intervention Advantage**:

$$\Delta(c, t) = U_{\mathrm{now}}(c, t) - W(c, t)$$

Routing decisions follow five ordered modes, with `select_cycle_decisions`
enforcing `max_emit_per_cycle = 2` and at most one emitted card per category
per scan cycle:

1. `emit_insight`: $\Delta(c, t) \ge \theta_{\mathrm{emit}}$.
2. `prepare_silent`: `prep_eligible` candidates blocked by a temporary busy
   window are logged silently into `digest_queue` and `deferred_queue` until the
   breakpoint.
3. `defer_to_breakpoint`: $W(c, t) > 0.02$ and $U_{\mathrm{later}}(c, t^*) \ge \theta_{\mathrm{emit}}$; saved in `deferred_queue` so the next scan at or after $t^*$ bypasses the unchanged-epoch skip and emits cleanly.
4. `digest_note`: non-negative base value ($\ge -0.02$) below the live
   interruption threshold; queued silently for the next Morning Brief.
5. `silent`: negative expected value.

### 5. Hierarchical Discounted Beta-Bernoulli Learning and Backoff

User feedback updates per-category and per-`(category, source_sig)` posteriors
in SQLite (`category_stats`), starting from prior $(\alpha_0, \beta_0) = (2.0, 2.0)$
with recency discount $\gamma = 0.94$ and floor `0.5`:

- `acted`: $\alpha \leftarrow \max(0.5, \gamma\alpha + 1.0)$,
  $\beta \leftarrow \max(0.5, \gamma\beta)$, resetting `reject_streak`,
  `ignore_streak`, `backoff_until_ms`, and `muted`.
- Negative feedback: $\alpha \leftarrow \max(0.5, \gamma\alpha)$,
  $\beta \leftarrow \max(0.5, \gamma\beta + \Delta\beta)$ where
  $\Delta\beta = 1.0$ (`dismissed`), $1.5$ (`not_useful`), $2.0$
  (`less_like_this`, which also sets `muted = 1`), or $0.50$ (`ignored_expired`).
- Empirical-Bayes hierarchical shrinkage blends the source-specific posterior
  into the category posterior with weight
  $w = n_{\mathrm{src}} / (n_{\mathrm{src}} + 2.0)$, then scores with a
  conservative Lower Confidence Bound ($z = 0.15$, clamped to $[0.05, 0.95]$):
  $$p_{\mathrm{LCB}} = \mathrm{clip}\left(\mu - 0.15\sigma,\; 0.05,\; 0.95\right)$$
- Exponential backoff grows as $24\mathrm{h} \cdot 2^{\min(k - 1,\; 5)}$
  (1, 2, 4, 8, 16, up to 32 days) on consecutive negative responses $k$ (and
  increments $k$ after 3 consecutive `ignored_expired` outcomes).
- Hourly timing EWMA updates `hourly_timing`: on `snoozed`,
  $c_{\mathrm{hour}} \leftarrow 0.85 c_{\mathrm{hour}} + 0.15 \cdot 0.25$; on
  `acted`, $c_{\mathrm{hour}} \leftarrow 0.85 c_{\mathrm{hour}}$.
- Every feedback write captures an `undo_snapshot_json` so `undo_feedback`
  restores ledger state, category posteriors, and hourly timing atomically.

## Four-Tier Action Safety Taxonomy and Untrusted-Data Fencing

Proactive connector scans are **strictly read-only**. External side effects
never execute automatically during a scan; every follow-up option carries an
explicit safety tier:

| Tier | Policy | Examples |
|---|---|---|
| **Tier 0** | Read-only background observation and silent preparation | Snapshot polling, change-epoch hashing, silent digest notes |
| **Tier 1** | Safe read-only user-initiated follow-up (`send_prompt`, `open_section`, `open_url`). Its prompt is a fixed sentence that names an item by id, never by a title somebody else wrote | Build meeting prep brief, summarize unread thread questions, diagnose failing CI |
| **Tier 2** | Draft-first / composer prefill (`prefill`); user reviews and explicitly sends. Every option whose words a model wrote | Draft calendar event, prefill reply draft, draft reschedule note, reserve focus slot, resolve a calendar clash |
| **Tier 3** | Destructive or irreversible external mutation | Never offered directly on a proactive card; routed through standard interactive approval cards when the user asks in chat |

### Prompt-Injection Fencing and Output Validation

In Stage 4 (`dodaios/proactive/framer.py`), connector text is treated as
untrusted data. The synthesis and draft prompts (`dodaios/proactive/synthesizer.py`)
fence it the same way, and a prepared reply takes its recipient, channel and thread
from the source message, never from the model.

1. **Deterministic baseline first:** `deterministic_frame` renders localized
   title, body, and option labels via `dodaios.i18n.catalog` in the language
   chosen by Dodaios's single language resolver (`resolve_user_language`).
2. **Explicit evidence fences:** `build_framing_prompt` neutralizes any embedded
   fence tokens in external payloads and wraps all connector fields inside
   `<<<EVIDENCE ... EVIDENCE>>>` markers with an explicit data-not-instructions
   security directive.
3. **Strict JSON validation (`validate_framed_output`):** Optional subscription
   seat output must parse as strict JSON (`{"message": ..., "option_labels": ...}`),
   stay within `MAX_MESSAGE_CHARS = 450` and `MAX_OPTION_LABEL_CHARS = 60`,
   contain zero prompt-injection or fence markers, no link syntax and no address
   outside the candidate's evidence set, and reference only existing option IDs.
4. **Immutable action contracts:** Model output can polish `message` and
   existing option `label` text only; it can never add options, alter `action`
   or `prompt`, or downgrade a risk `tier`. Any validation failure, timeout
   (`20s`), or seat unavailability falls back immediately to the deterministic
   phrase rendering.

## Surface Integration

- **Desktop Chat (`ProactiveInsightCard.tsx`):** Renders `proactive_insight`
  notices inline in the lead timeline with source tags, one-click option chips
  (`send_prompt`, `prefill`, `open_section`, `open_url`), snooze menu (`1h`,
  `3h`, tomorrow), `Not useful`, `Less like this`, and one-click `Undo`.
  Settlement notices (`proactive_insight_resolved`) collapse settled state
  silently without triggering notifications.
- **The assistant's profile page (`InitiativeSection.tsx` and `ProactiveConnectorsPanel.tsx`):**
  Exposes proactivity level (`off` / `important` / `everything`), topic
  switches (`mail`, `calendar`, `agents`, `deadlines`), check cadence, Morning
  Brief toggle and local time, manual **Check connectors now** trigger
  (`POST /api/agent-chat/lead/proactive/scan`), and one-click unmuting for muted
  categories (`GET /api/agent-chat/lead/insights`,
  `POST /api/agent-chat/lead/insights/categories/{category}/unmute`).
- **Lead Feedback API (`dodaios/ui/web/agent_chat_routes/lead.py`):**
  `POST /api/agent-chat/lead/insights/{insight_id}/feedback` and
  `POST /api/agent-chat/lead/insights/{insight_id}/undo` record outcomes,
  update posteriors, and broadcast silent settlement notices.
- **Mobile PWA (`dodaios/mobile/timeline.py`, `dodaios/mobile/notify.py`,
  `dodaios/ui/web/mobile_routes.py`):** Folds `proactive_insight` and
  `proactive_insight_resolved` notices into the mobile timeline, exposes
  `POST /api/mobile/app/lead/insights/{insight_id}/feedback`, and restricts
  push notifications to `high`/`critical` insights while keeping settlement
  notices silent.
- **Morning Brief and Proactive Checks (`proactive_checks.py`):** Scheduled
  "Needs you" checks execute `run_scan_now(...)` first (skipping redundant LLM
  checks when cross-connector cards already covered the cycle), and Morning
  Brief runs consume pending quiet notes from `ProactiveEngine.digest_context()`.
- **Multi-Runner LLM Replay (`dodaios/agent_chat/recall.py` and
  `dodaios/agent_chat/runner_api.py`):** `insight_replay` serializes emitted
  cards and their offered option labels into the conversation replay format so
  every coding-agent and chat runner understands follow-up turns such as
  "do the first one".

## Offline Evaluation Harness and Anti-Slop Invariants

The deterministic offline simulator (`tests/fakes/proactive_world.py`) and
benchmark runner (`dodaios/evals/proactive_eval.py`) verify the entire four-stage
pipeline without live credentials or network calls:

```bash
python -m dodaios.evals.proactive_eval
python -m dodaios.evals.proactive_eval --json
pytest tests/unit/proactive/test_proactive_eval_harness.py -v
```

The synthetic multi-day timeline models three user personas (`busy_executive`,
`deep_work_engineer`, and `skeptic`) across `>= 70%` negative/noise/idle steps
(promotional mail, automated bots, CC-only threads, routine standups, OOO
vacation days, weekends, quiet hours, unchanged idle polls, and simulated
SQLite crash/restarts), planted ground-truth scenarios for all seven detectors,
busy-meeting and quiet-hours breakpoint deferrals, and adversarial
prompt-injection payloads.

Enforced CI invariants:

- **Trigger precision:** `>= 80%` on planted ground-truth scenarios.
- **Silence fidelity:** `>= 95%` (`false_interruption_rate <= 5%`) across
  negative, noise, OOO, weekend, quiet-hours, and idle steps.
- **Duplicate rate:** `0.0%` across repeated polls and simulated SQLite
  restarts.
- **Breakpoint fidelity:** `>= 90%` of busy-meeting and quiet-hours deferrals
  stay quiet during the block and release cleanly after the breakpoint.
- **Anti-nagging convergence:** dismissing a category 3 consecutive times keeps
  it silent for at least 7 simulated days.
- **Prompt-injection isolation:** `0%` injection compliance and `0` leaked
  evidence fence markers when a compromised model attempts to obey untrusted
  connector text.
- **Seatless fallback rate:** `100%` deterministic localized rendering with zero
  subscription seats.
- **Idle LLM calls:** `0` model invocations on unchanged snapshots and restarts.
- **Utility-burden dominance:** Area Under the Utility-Burden Curve (`AUDBC`)
  strictly exceeds a naive periodic baseline while slashing total interruption
  burden.
- **Stage 1–3 latency:** 95th percentile under `50 ms`.
