import { useEffect, useRef, useState } from "react";
import { Gauge } from "lucide-react";
import { fill, useT } from "@/i18n";
import {
  fetchAgentAccounts,
  fetchAgentUsage,
  type AccountUsage,
  type AgentAccount,
  type UsageWindow,
} from "@/lib/agentAccountsApi";
import { cn } from "@/lib/utils";
import { isSectionOnScreen } from "@/store/tiling";
import { UsageDetails } from "../sidePanel/subscriptions/SubscriptionsTab";
import { headlineWindow, tightestWindow, windowLength } from "../sidePanel/subscriptions/subscriptionsModel";
import { ThreadMenuHeading, ThreadPopover } from "./ThreadPopover";

/**
 * Never faster than the server's usage cache (`agent_usage.USAGE_TTL_S`): a
 * plan percentage moves over minutes, and every tick is jittered (AP-33).
 */
const MIN_POLL_MS = 60_000;
const POLL_JITTER_MS = 10_000;

const BAR_TONE: Record<string, string> = {
  normal: "bg-primary",
  warning: "bg-warning",
  critical: "bg-destructive",
};

const TEXT_TONE: Record<string, string> = {
  normal: "",
  warning: "text-warning",
  critical: "text-destructive",
};

const BANNER_TONE: Record<string, string> = {
  normal: "border-border/70 bg-sheen/[0.03]",
  warning: "border-warning/35 bg-warning/10",
  critical: "border-destructive/40 bg-destructive/10",
};

export interface PlanReading {
  account: AgentAccount;
  usage: AccountUsage;
}

export interface AgentQuotaSummary {
  percent: number;
  severity: "normal" | "warning" | "critical";
  label: string;
  summary: string;
}

function buildPlanReadings(
  accounts: { platforms?: Array<{ platform: string; active_account?: string | null; accounts?: AgentAccount[] }> } | null | undefined,
  usage: { accounts?: AccountUsage[] } | null | undefined,
): Record<string, PlanReading> {
  const byId = new Map((usage?.accounts ?? []).map((entry) => [entry.account_id, entry]));
  const result: Record<string, PlanReading> = {};
  for (const group of accounts?.platforms ?? []) {
    const active = group.accounts?.find((entry) => entry.id === group.active_account);
    const found = active ? byId.get(active.id) : undefined;
    if (active && found) result[group.platform] = { account: active, usage: found };
  }
  return result;
}

function formatChip(t: (key: string) => string, limit: string, percent: number): string {
  if (typeof fill === "function") {
    const rendered = fill(t("ide_threads.plan_usage.chip"), { limit, percent });
    if (rendered !== "ide_threads.plan_usage.chip") return rendered;
  }
  return `${limit} ${percent}%`;
}

/**
 * Active-seat plan usage for every coding CLI that publishes limits, loaded
 * whenever the composer's agent picker opens. Fails silently when the backend
 * has no usage route or a test leaves `fetch` unmocked.
 */
export function usePlanUsages(openCount: number, enabled: boolean): Record<string, PlanReading> {
  const [readings, setReadings] = useState<Record<string, PlanReading>>({});
  useEffect(() => {
    if (!enabled) {
      setReadings({});
      return;
    }
    if (openCount <= 0) return;
    let alive = true;
    const load = async () => {
      try {
        const [accounts, usage] = await Promise.all([fetchAgentAccounts(), fetchAgentUsage()]);
        if (alive) setReadings(buildPlanReadings(accounts, usage));
      } catch (error) {
        console.debug("plan usage unavailable", error);
      }
    };
    void load();
    return () => {
      alive = false;
    };
  }, [openCount, enabled]);
  return readings;
}

/**
 * The plan usage of the subscription a coding CLI runs on now: its active seat.
 * Polled while the IDE is in front; a failed tick keeps the last reading, and
 * an older backend without the usage route simply shows nothing.
 */
export function usePlanUsage(platform: string): PlanReading | null {
  // Instance-scoped SWR cache keeps the chip from flashing away and popping
  // back in when switching between threads on different CLIs.
  const cacheRef = useRef<Map<string, PlanReading | null>>(new Map());
  const [state, setState] = useState<{ platform: string; reading: PlanReading | null }>({ platform: "", reading: null });
  useEffect(() => {
    if (!platform) { setState({ platform: "", reading: null }); return; }
    let alive = true;
    let timer: number | undefined;
    let pollMs = MIN_POLL_MS;
    const tick = async () => {
      if (document.visibilityState !== "hidden" && isSectionOnScreen("agentic-ide")) {
        try {
          const [accounts, usage] = await Promise.all([fetchAgentAccounts(), fetchAgentUsage()]);
          if (usage) pollMs = Math.max(MIN_POLL_MS, usage.ttl_seconds * 1000);
          const next = buildPlanReadings(accounts, usage)[platform] ?? null;
          cacheRef.current.set(platform, next);
          if (alive) setState({ platform, reading: next });
        } catch (error) {
          console.debug("plan usage unavailable", error);
        }
      }
      if (alive) timer = window.setTimeout(tick, pollMs + Math.random() * POLL_JITTER_MS);
    };
    void tick();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [platform]);
  if (!platform) return null;
  return state.platform === platform ? state.reading : (cacheRef.current.get(platform) ?? null);
}

/** The chip's few words for a limit: "5 h", "Week", "Month", or the provider's own name. */
function shortLabel(t: (key: string) => string, window: UsageWindow): string {
  if (window.kind === "session") return windowLength(window.window_minutes) || t("ide_threads.plan_usage.session");
  if (window.kind === "weekly") return t("ide_threads.plan_usage.weekly");
  if (window.kind === "weekly_scoped") {
    return window.scope_label
      ? fill(t("ide_threads.plan_usage.weekly_scoped"), { scope: window.scope_label })
      : t("ide_threads.plan_usage.weekly");
  }
  if (window.kind === "monthly") return t("ide_threads.plan_usage.monthly");
  return window.raw_label || t("ide_threads.plan_usage.other");
}

/** The tightest readable window of an agent's subscription, for compact picker badges. */
export function summarizePlanUsage(
  reading: PlanReading | null | undefined,
  t: (key: string) => string,
): AgentQuotaSummary | null {
  const worst = tightestWindow(reading?.usage ?? null);
  if (!worst) return null;
  const percent = Math.round(Math.min(100, Math.max(0, worst.percent)));
  const label = shortLabel(t, worst);
  const severity: AgentQuotaSummary["severity"] =
    worst.severity === "critical" || worst.severity === "warning" ? worst.severity : "normal";
  return {
    percent,
    severity,
    label,
    summary: formatChip(t, label, percent),
  };
}

/**
 * Compact subscription quota strip drawn at the top of an agent's page inside
 * the composer picker, so the person sees remaining headroom before choosing.
 */
export function ComposerQuotaBar({ reading }: { reading: PlanReading }) {
  const t = useT();
  const worst = tightestWindow(reading.usage);
  if (!worst) return null;
  const unscoped = reading.usage.windows.filter((window) => window.kind !== "weekly_scoped");
  const shown = (unscoped.length > 0 ? unscoped : reading.usage.windows).slice(0, 2);
  const plan = reading.usage.plan?.trim() || reading.account.tier?.trim() || "";
  return (
    <div
      data-testid="composer-model-quota"
      data-severity={worst.severity}
      className={cn(
        "mx-2 mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border px-2 py-1 text-[11px] text-muted-foreground",
        BANNER_TONE[worst.severity] ?? BANNER_TONE.normal,
      )}
    >
      <span className="inline-flex items-center gap-1 font-medium text-foreground/85">
        <Gauge aria-hidden className="h-3 w-3 shrink-0" />
        {plan && <span className="max-w-[110px] truncate">{plan}</span>}
      </span>
      {shown.map((window, index) => {
        const percent = Math.round(Math.min(100, Math.max(0, window.percent)));
        const label = shortLabel(t, window);
        return (
          <span
            key={`${window.kind}-${window.scope_label ?? window.raw_label ?? index}`}
            data-testid="composer-model-quota-window"
            data-severity={window.severity}
            data-exhausted={percent >= 100 ? "true" : undefined}
            className="inline-flex items-center gap-1.5"
          >
            <span aria-hidden className="h-1.5 w-8 shrink-0 overflow-hidden rounded-full bg-muted">
              <span
                className={cn("block h-full rounded-full", BAR_TONE[window.severity] ?? BAR_TONE.normal)}
                style={{ width: `${percent}%` }}
              />
            </span>
            <span className={cn("tabular-nums", TEXT_TONE[window.severity])}>{formatChip(t, label, percent)}</span>
          </span>
        );
      })}
    </div>
  );
}

/**
 * How much of the plan the thread's agent runs on is spent, at the right end
 * of the strip under the composer. The chip names the plan's weekly limit
 * (`headlineWindow`); a click shows every limit of the plan, model-scoped
 * ones included, with its reset time. Nothing is
 * drawn when the CLI has no readable plan (an API key, a signed-out seat, a
 * CLI that publishes no usage) — an empty spot is honest, a guessed number is not.
 */
export function ThreadPlanUsage({ platform, className }: {
  /** The Agentic IDE registry key of the thread's CLI ("claude", "codex", …); "" = none. */
  platform: string;
  className: string;
}) {
  const t = useT();
  const reading = usePlanUsage(platform);
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const shown = headlineWindow(reading?.usage ?? null);
  if (!reading || !shown) return null;

  const percent = Math.round(Math.min(100, Math.max(0, shown.percent)));
  const label = shortLabel(t, shown);
  const plan = reading.usage.plan?.trim() || reading.account.tier?.trim() || "";
  const who = reading.account.email || reading.account.label;
  const title = fill(t("ide_threads.plan_usage.title"), { plan: plan || who, limit: label, percent });
  return <>
    <button ref={anchor} type="button" className={cn(className, "shrink-0")} aria-haspopup="dialog" aria-expanded={open}
      data-testid="thread-plan-usage" data-severity={shown.severity} data-exhausted={percent >= 100 ? "true" : undefined} title={title} onClick={() => setOpen(!open)}>
      <Gauge aria-hidden className="h-3.5 w-3.5 shrink-0" />
      {plan && <span className="max-w-[120px] truncate">{plan}</span>}
      <span aria-hidden className="h-1.5 w-10 shrink-0 overflow-hidden rounded-full bg-muted">
        <span className={cn("block h-full rounded-full", BAR_TONE[shown.severity] ?? BAR_TONE.normal)} style={{ width: `${percent}%` }} />
      </span>
      <span className={cn("shrink-0 tabular-nums", TEXT_TONE[shown.severity])}>{fill(t("ide_threads.plan_usage.chip"), { limit: label, percent })}</span>
    </button>
    <ThreadPopover anchor={anchor} open={open} onClose={() => setOpen(false)} label={t("ide_threads.plan_usage.heading")} side="top" align="end" width={280}>
      <ThreadMenuHeading>{plan ? `${t("ide_threads.plan_usage.heading")} · ${plan}` : t("ide_threads.plan_usage.heading")}</ThreadMenuHeading>
      <p className="truncate px-2 pb-2 text-[11px] text-muted-foreground">{who}</p>
      <div className="px-2 pb-2" data-testid="thread-plan-usage-details">
        <UsageDetails usage={reading.usage} now={Date.now()} />
      </div>
    </ThreadPopover>
  </>;
}
