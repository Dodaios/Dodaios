# Devin Usage Limits — Architecture (`sad.md`)

## Scope

Small (`S`, `quick` route) change with no new HTTP routes, no schema/storage
migrations, and no new dependencies.

## Design

1. **Protobuf decoding (`dodaios/agent_usage.py`):**
   - `_pb_signed(value)` converts 64-bit two's-complement varints to signed ints.
   - `_pb_double(value)` unpacks wire-type-1 8-byte IEEE-754 doubles (finite only).
   - `_devin_timestamp(raw)` decodes `google.protobuf.Timestamp` (`plan_end`, field 3).
   - `_devin_quota_window` checks `hide_field`, then reads `remaining_field` (signed)
     or defaults to `0` when omitted in proto3 and the quota is active (`reset > 0`
     or `billing_strategy == 2`).
   - `_devin_total_window` emits optional ACU (19/20) and dollar (21/22) windows
     with `raw_label` carrying `<used> / <limit>`.
2. **Headline & exhausted state (frontend):**
   - `headlineWindow` in `subscriptionsModel.ts` checks `unscoped.find((w) => w.percent >= 100)`
     before selecting `weekly`.
   - `UsageBar` in `SubscriptionsTab.tsx` switches from `ide_side_panel.subscriptions.used`
     to `ide_side_panel.subscriptions.exhausted` (added across `en`, `pt`, `de`, `es`, `zh`)
     and sets `data-exhausted="true"` when `percent >= 100`.
   - `ThreadPlanUsage.tsx` sets `data-exhausted="true"` on exhausted chips/windows.
