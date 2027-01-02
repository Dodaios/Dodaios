# Devin Usage Limits (`BL-004`)

## Problem

Devin plan usage is read from the unary protobuf RPC
`/exa.seat_management_pb.SeatManagementService/GetUserStatus`. Today three
gaps make the display misleading or broken when quota runs out:

1. **Proto3 zero omission hides exhausted quotas.** `daily_quota_remaining_percent`
   (field 14) and `weekly_quota_remaining_percent` (field 15) are proto3 `int32`
   scalars, so the wire omits them when remaining reaches `0%` (`100%` used).
   `_devin_quota_window` treated absence as `None`, causing the meter to vanish
   at the exact moment the seat hit its limit (or fall back to `unavailable`
   when both quotas were depleted).
2. **Accumulated totals and daily label.** The daily window used `kind="other"`
   with no `raw_label`, rendering as generic `"Other limit"` instead of `"1 d"`,
   and optional `acu_consumed`/`acu_limit` (fields 19/20) and
   `dollars_consumed`/`dollars_limit` (fields 21/22) were ignored.
3. **Exhausted daily/session quota hidden on the thread chip.** `headlineWindow`
   always preferred `weekly` even when an unscoped window reached `100%`, and
   `UsageBar` used the same wording at `100%` as below `100%`.

## Requirements

- **FR-1 (Proto3 zero & signed varint):** When `hide_daily_quota` / `hide_weekly_quota`
  is false and either a positive reset timestamp is present or
  `PlanInfo.billing_strategy == 2` (`Quota`), an omitted remaining field decodes
  as `0%` remaining (`100%` used, `severity="critical"`). Negative two's-complement
  varints clamp to `100%` used (`critical`).
- **FR-2 (Window labels & totals):** Daily quota uses `kind="session"` with
  `window_minutes=1440` (`1 d`). Weekly quota uses `kind="weekly"` with
  `window_minutes=10080`. When `acu_limit > 0` or `dollars_limit > 0` is reported,
  emit an additional window showing the accumulated value and total
  (`"<used> / <limit> ACU"` or `"$<used> / $<limit>"`) with `plan_end` as reset.
- **FR-3 (Clear quota-exhausted UI):** `headlineWindow` promotes any exhausted
  (`percent >= 100`) unscoped window ahead of a non-exhausted weekly window,
  while keeping the existing weekly preference below `100%`. `UsageBar` renders
  a localized `"Limit reached (100%)"` label and `data-exhausted="true"` when
  `percent >= 100`.

## Test plan

- **Backend (`tests/unit/test_agent_usage.py`):**
  - Normal daily + weekly decoding (`session` 1440m + `weekly` 10080m).
  - Proto3 zero omission for daily only and for both daily + weekly -> `100%`
    `critical`, never `unavailable`.
  - Signed negative remaining varint -> clamped to `100%` `critical`.
  - `hide_daily_quota=1` still omits the hidden window even with reset present.
  - Optional `acu_consumed`/`acu_limit` and `dollars_consumed`/`dollars_limit`
    windows with formatted accumulated totals and `plan_end` reset.
- **Frontend (`ThreadPlanUsage.test.tsx`, `SubscriptionsTab.test.tsx`):**
  - `headlineWindow` promotes an exhausted (`100%`) daily/session window over a
    non-exhausted weekly window, while preserving `Week 59%` when session is `97%`.
  - Exhausted `UsageBar` renders localized limit-reached copy and `data-exhausted="true"`.
