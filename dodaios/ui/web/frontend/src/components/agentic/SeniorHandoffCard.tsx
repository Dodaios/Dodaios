import { ArrowUpRight, FileDiff, MessageCircle, ShieldCheck, Undo2 } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openCodingThread } from "./threads/openCodingThread";
import { retryOutcome, type Intervention, type Summary } from "./seniorNoticeData";

type T = ReturnType<typeof useT>;

function ruleLabel(t: T, rule: string) {
  return /^(C[1-7]|S[12])$/.test(rule) ? `${rule} · ${t(`agentic_senior.rules.${rule}`)}` : rule;
}

function caught(t: T, step: Intervention, detailed = false) {
  if (step.rules.length) return step.rules.map(r => ruleLabel(t, r)).join(", ");
  const items = step.checks.length ? step.checks : step.findings.map(f =>
    [`${f.file}:${f.line}`, f.problem, detailed && f.fix].filter(Boolean).join(" · "));
  if (!items.length) return t(`agentic_senior.${step.template === "T3" ? "review_objected" : "checks_failed"}`);
  const text = items.join(", ");
  if (detailed || text.length <= 140) return text;
  const first = Array.from(items[0]);
  const preview = first.length > 120 ? `${first.slice(0, 120).join("")}…` : items[0];
  return items.length === 1 ? preview : `${preview} ${fill(t("agentic_senior.more"), { count: items.length - 1 })}`;
}

export function RetryBadge({ step, outcome }: { step: Intervention; outcome: string }) {
  const t = useT();
  const label = caught(t, step);
  const details = caught(t, step, true);
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-2 gap-y-1 px-1 text-xs">
      <span className="inline-flex items-center gap-1.5 rounded-full bg-warning/10 px-2.5 py-1 font-medium">
        <Undo2 aria-hidden className="shrink-0 text-warning" size={14} />{t("agentic_senior.sent_back")}
      </span>
      {label === details ? <span>{label}</span> : (
        <details className="min-w-0 max-w-full">
          <summary className="cursor-pointer">{label}</summary>
          <p className="mt-1 text-muted-foreground">{details}</p>
        </details>
      )}
      <span className="text-muted-foreground">{outcome
        ? fill(t("agentic_senior.retry"), { result: t(`agentic_senior.verdict.${retryOutcome.parse(outcome)}`) })
        : t("agentic_senior.pending")}</span>
      {!outcome && !!step.paths.length && <code className="w-full text-muted-foreground">{step.paths.join(" · ")}</code>}
    </div>
  );
}

function change(t: T, s: Summary) {
  const count = s.files ?? s.paths.length;
  if (!count) return t(s.files === 0 && s.scan_status === "clean" ? "agentic_senior.no_change" : "agentic_senior.no_diff");
  if (!s.paths.length) return fill(t("agentic_senior.files"), { count });
  const shown = s.paths.slice(0, 2);
  const rest = count - shown.length;
  const more = rest > 0 ? fill(t("agentic_senior.more"), { count: rest }) : "";
  return [shown.join(", "), more].filter(Boolean).join(" ");
}

function evidence(t: T, s: Summary) {
  const facts: string[] = [];
  if (s.decision_refs.length) facts.push(fill(t("agentic_senior.recalled"), { count: s.decision_refs.length }));
  if (s.scan_status === "clean") facts.push(t("agentic_senior.clean"));
  if (s.review_status === "approve") facts.push(t("agentic_senior.approved"));
  if (s.verdict === "self_checked") facts.push(t("agentic_senior.agent_checks"));
  if (s.local_checks.length) {
    const passed = s.local_checks.filter(c => c.status === "passed" && c.exit_code === 0).length;
    facts.push(fill(t("agentic_senior.local"), { passed, total: s.local_checks.length }));
  }
  if (s.ci_status === "passing") facts.push(t("agentic_senior.ci_passed"));
  if (s.ci_status === "failing") facts.push(t("agentic_senior.ci_failed"));
  if (s.ci_status === "running") facts.push(t("agentic_senior.ci_running"));
  return facts.join(" · ") || t("agentic_senior.no_evidence");
}

const causes = new Set([
  "no_evidence", "unattributed", "incomplete_diff", "uncommitted", "ci_running", "ci_failed", "local_failed",
  "review_unavailable", "review_objected", "scan_findings", "turn_failed", "not_confirmed",
  "review_no_seat", "review_ungrounded", "review_partial", "review_limit", "review_restart",
  "local_timeout", "local_inconclusive",
]);

function remaining(t: T, s: Summary) {
  if (s.verdict === "needs_decision" && s.decision_question) return s.decision_question;
  if (s.verdict === "failed" || s.verdict === "unverified") {
    const code = s.reason_code && causes.has(s.reason_code) ? s.reason_code : "not_confirmed";
    return t(`agentic_senior.${code}`);
  }
  return t(`agentic_senior.needs.${s.verdict}`);
}

function locations(t: T, source: Pick<Summary, "scan_findings" | "findings">) {
  return [
    ...source.scan_findings.map(f => `${f.path}${f.line ? ":" + f.line : ""} · ${ruleLabel(t, f.rule)}`),
    ...source.findings.map(f => [`${f.file}:${f.line}`, f.problem, f.fix].filter(Boolean).join(" · ")),
  ];
}

function Trace({ summary: s }: { summary: Summary }) {
  const t = useT();
  return (
    <details className="border-t border-border/70 pt-2 text-xs">
      <summary className="cursor-pointer font-medium text-muted-foreground hover:text-foreground">{t("agentic_senior.trace")}</summary>
      <div className="mt-2 space-y-1.5">
        <code className="block text-muted-foreground">{s.run_id}</code>
        {s.commit && <code className="block">{s.commit}</code>}
        {s.paths.map(path => <code key={path} className="block">{path}</code>)}
        {s.review_status === "approve" && !!s.reviewed_lines.length && (
          <p>{t("agentic_senior.reviewed_lines")} · <code>{s.reviewed_lines.join(", ")}</code></p>
        )}
        {s.decision_refs.map(id => {
          const d = s.decisions.find(entry => entry.id === id);
          return <div key={id} className="border-l-2 border-border pl-2">
            <code>{id} {d?.source_ev}</code>
            {d && <><p>{d.rule}</p><p className="text-muted-foreground">{d.reason}</p></>}
            {!!d?.paths.length && <p>{t("agentic_senior.applies_to")} · <code>{d.paths.join(", ")}</code></p>}
          </div>;
        })}
        {s.interventions.map((step, index) => (
          <div key={index}>
            <p>{t("agentic_senior.sent_back")} · {caught(t, step, true)}</p>
            {!!(step.scan_findings.length || step.paths.length) && (
              <code>{step.scan_findings.length ? locations(t, step).join(" · ") : step.paths.join(" · ")}</code>
            )}
          </div>
        ))}
        {s.local_checks.map((check, i) => {
          const status = check.status === "passed" && check.exit_code !== 0 ? "error" : check.status;
          return <p key={i}>
            <code>{check.command}</code> · {t(`agentic_senior.check.${status}`)}
            {check.exit_code != null && ` (${check.exit_code})`} · {check.duration_ms} ms
          </p>;
        })}
        {s.ci_failing.length > 0 && <p>{t("agentic_senior.ci_failed")} · {s.ci_failing.join(", ")}</p>}
        {locations(t, s).map((text, i) => <p key={i}>{text}</p>)}
        {s.session_id && <button type="button" className="inline-flex items-center gap-1 underline underline-offset-4"
          onClick={() => openCodingThread(s.session_id)}>
          {t("society.chat.coding_thread_open")}<ArrowUpRight aria-hidden size={13} />
        </button>}
      </div>
    </details>
  );
}

export function SeniorHandoffCard({ summary: s }: { summary: Summary }) {
  const t = useT();
  const confirmed = s.verdict === "verified" || s.verdict === "local_verified";
  const issues = locations(t, s);
  return (
    <section className="space-y-2.5 rounded-xl border border-border bg-card px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 font-semibold"><FileDiff aria-hidden size={16} />{t("agentic_senior.changed")}</h3>
        <span className={cn("rounded-full bg-muted px-2.5 py-1 text-xs font-medium",
          confirmed && "bg-success/10 text-success", s.verdict === "failed" && "bg-destructive/10 text-destructive")}>
          {t(`agentic_senior.verdict.${s.verdict}`)}
        </span>
      </div>
      <p className="pl-6 text-[13px]">
        {change(t, s)}
        {s.commit && <code className="ml-2 text-xs text-muted-foreground">{s.commit.slice(0, 10)}</code>}
        {(s.added > 0 || s.deleted > 0) && <code className="ml-2 inline-flex gap-1 text-xs">
          <span className="text-success">+{s.added}</span><span className="text-destructive">−{s.deleted}</span>
        </code>}
        {s.outcome && <span className="block">{fill(t("agentic_senior.outcome"), { outcome: s.outcome })}</span>}
      </p>
      <div>
        <h3 className="flex items-center gap-2 font-semibold"><ShieldCheck aria-hidden size={16} />{t("agentic_senior.caught")}</h3>
        <div className="pl-6 text-[13px]">
          {s.interventions.map((step, index) => <p key={index}>{t("agentic_senior.sent_back")} · {caught(t, step)}</p>)}
          <p>{evidence(t, s)}</p>
        </div>
      </div>
      <div>
        <h3 className="flex items-center gap-2 font-semibold"><MessageCircle aria-hidden size={16} />{t("agentic_senior.call")}</h3>
        <div className="pl-6 text-[13px]">
          <p>{remaining(t, s)} {s.truncated && s.reason_code !== "incomplete_diff" && t("agentic_senior.incomplete_diff")}</p>
          {!!issues.length && <p>{issues[0]}</p>}
        </div>
      </div>
      <Trace summary={s} />
    </section>
  );
}
