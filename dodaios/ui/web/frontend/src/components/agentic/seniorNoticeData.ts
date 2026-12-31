import { z } from "zod";

// Validate persisted notices as well as live events. The English prose fields
// are for the lead. The window uses the same evidence in its current language.
const strings = z.array(z.string()).default([]);
const decision = z.object({
  id: z.string(), rule: z.string(), reason: z.string(), paths: strings, source_ev: z.string().optional(),
});
const findings = z.array(z.object({
  file: z.string(), line: z.number(), problem: z.string(), fix: z.string().optional(),
})).default([]);
const scan = z.array(z.object({
  rule: z.string(), path: z.string(), line: z.number().nullish(),
})).default([]);
const intervention = z.object({
  iteration: z.number(), template: z.string(), rules: strings, paths: strings, checks: strings,
  findings, scan_findings: scan,
});
const check = z.object({
  command: z.string(), exit_code: z.number().nullable(), duration_ms: z.number(),
  status: z.enum(["passed", "failed", "timeout", "skipped", "error"]),
});
const run = { run_id: z.string().min(1), session_id: z.string() };
const verdict = z.enum([
  "verified", "local_verified", "self_checked", "unverified", "failed", "superseded", "needs_decision",
]);

export const seniorNotice = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("pushback_warning"), paths: strings,
    reason: z.enum(["decision_conflict", "high_risk", "wide_scope", "ambiguous", "missing_intent"]),
    conflicts: z.array(z.object({ decision, evidence: z.string() })).default([]),
  }),
  z.object({
    kind: z.literal("drift_detected"), ...run, turn_id: z.string().min(1), paths: strings, actions: strings,
    count: z.number(), reason: z.enum(["repeated_failure", "outside_scope", "stalled_tool"]),
  }),
  intervention.extend({ kind: z.literal("follow_up_sent"), ...run }),
  z.object({
    kind: z.literal("senior_handoff"), ...run, paths: strings, commit: z.string().default(""),
    outcome: z.string().optional(), verdict: verdict.catch("unverified"), added: z.number().default(0), deleted: z.number().default(0),
    decision_refs: strings, decisions: z.array(decision).default([]),
    interventions: z.array(intervention).default([]), local_checks: z.array(check).default([]),
    ci_status: z.string().optional(), ci_failing: strings, review_status: z.string().optional(), reviewed_lines: strings,
    scan_status: z.string().optional(), files: z.number().nullish(), truncated: z.boolean().optional(),
    scan_findings: scan, findings, decision_question: z.string().optional(), reason_code: z.string().optional(),
  }),
]);

export type SeniorData = z.infer<typeof seniorNotice>;
export type Warning = Extract<SeniorData, { kind: "pushback_warning" }>;
export type Drift = Extract<SeniorData, { kind: "drift_detected" }>;
export type Summary = Extract<SeniorData, { kind: "senior_handoff" }>;
export type Intervention = z.infer<typeof intervention>;
export const retryOutcome = verdict.or(z.literal("retried")).catch("unverified");
