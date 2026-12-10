import { useState } from "react";
import { Plus } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { DailyOverviewPoint, OverviewMetrics } from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import {
  formatDurationSeconds,
  formatShortDate,
  formatUsd,
  tr,
} from "./agentsFormat";

export interface OpsOverviewViewProps {
  overview: OverviewMetrics | null;
  loading: boolean;
  onRefreshWindow: (days: number) => Promise<void>;
  onOpenCreate: (mode?: "agent" | "team") => void;
}

function DailySessionsSvg({
  series,
  emptyLabel,
}: {
  series: readonly DailyOverviewPoint[];
  emptyLabel: string;
}) {
  const maxSessions = series.reduce((max, pt) => Math.max(max, pt.sessions), 0);
  if (series.length === 0 || maxSessions === 0) {
    return (
      <div
        data-testid="overview-chart-empty"
        className="flex h-[160px] flex-col justify-end border-b border-border pb-3"
      >
        <p className="text-sm text-muted-foreground">{emptyLabel}</p>
      </div>
    );
  }

  const chartHeight = 144;
  const barAreaHeight = 112;
  const viewWidth = Math.max(series.length * 24, 320);
  const slotWidth = viewWidth / series.length;
  const barWidth = Math.max(6, Math.min(18, slotWidth * 0.62));
  const labelStride = series.length > 14 ? 5 : series.length > 7 ? 2 : 1;

  return (
    <div className="w-full overflow-x-auto">
      <svg
        role="img"
        aria-label="Daily agent sessions chart"
        data-testid="overview-sessions-svg"
        viewBox={`0 0 ${viewWidth} ${chartHeight}`}
        className="h-[160px] w-full"
        preserveAspectRatio="none"
      >
        <line
          x1={0}
          y1={barAreaHeight + 4}
          x2={viewWidth}
          y2={barAreaHeight + 4}
          stroke="hsl(var(--border))"
          strokeWidth={1}
        />
        {series.map((point, index) => {
          const x = index * slotWidth + (slotWidth - barWidth) / 2;
          const totalH =
            point.sessions > 0 ? Math.max(3, (point.sessions / maxSessions) * barAreaHeight) : 0;
          const errRatio = point.sessions > 0 ? Math.min(1, point.errors / point.sessions) : 0;
          const errH = point.errors > 0 ? Math.max(2, totalH * errRatio) : 0;
          const okH = Math.max(0, totalH - errH);
          const yTop = barAreaHeight + 4 - totalH;
          const showLabel = index % labelStride === 0 || index === series.length - 1;

          return (
            <g key={point.date}>
              <title>
                {`${point.date}: ${point.sessions} sessions, ${point.errors} errors, ${formatUsd(point.spend_usd)}`}
              </title>
              {okH > 0 && (
                <rect
                  x={x}
                  y={yTop}
                  width={barWidth}
                  height={okH}
                  rx={2}
                  fill="hsl(var(--accent))"
                />
              )}
              {errH > 0 && (
                <rect
                  x={x}
                  y={yTop + okH}
                  width={barWidth}
                  height={errH}
                  rx={2}
                  fill="hsl(var(--destructive))"
                />
              )}
              {showLabel && (
                <text
                  x={x + barWidth / 2}
                  y={chartHeight - 6}
                  textAnchor="middle"
                  fill="hsl(var(--muted-foreground))"
                  fontSize="11"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {formatShortDate(point.date)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function OpsOverviewView({
  overview,
  loading,
  onRefreshWindow,
  onOpenCreate,
}: OpsOverviewViewProps) {
  const t = useT();
  const [windowDays, setWindowDays] = useState<number>(overview?.window_days ?? 30);

  const handleWindowChange = (days: number) => {
    setWindowDays(days);
    void onRefreshWindow(days);
  };

  const sessionsTotal = overview?.sessions_total ?? 0;
  const activeSessions = overview?.active_sessions ?? 0;
  const agentsTotal = overview?.agents_total ?? 0;
  const terminalErrors = overview?.terminal_errors ?? 0;
  const totalRuns = overview?.total_runs ?? 0;
  const errorRateDisplay =
    overview && overview.error_rate !== null && totalRuns > 0
      ? `${(overview.error_rate * 100).toFixed(1)}%`
      : "—";
  const spendDisplay = formatUsd(overview?.spend_usd ?? 0);
  const activeTimeDisplay = formatDurationSeconds(overview?.active_seconds ?? 0);
  const pendingApprovals = overview?.pending_approvals ?? 0;
  const probes = overview?.environment_probes;

  return (
    <div
      data-testid="ops-overview-view"
      className="flex-1 min-w-0 overflow-y-auto bg-background"
    >
      <div className="mx-auto w-full max-w-page space-y-group px-7 py-7">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold text-foreground-strong">
              {tr(t, "agents.overview.title", "Agents")}
            </h1>
            <p className="mt-1 text-sm text-foreground-secondary">
              {tr(
                t,
                "agents.overview.subtitle",
                "Operational summary across sessions, errors, spend, and runtimes.",
              )}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div
              role="group"
              aria-label="Time window"
              className="inline-flex rounded-md border border-border bg-card p-0.5"
            >
              {[7, 30].map((days) => (
                <button
                  key={days}
                  type="button"
                  onClick={() => handleWindowChange(days)}
                  aria-pressed={windowDays === days}
                  className={cn(
                    "rounded-control px-2.5 py-1 text-xs font-medium tabular-nums transition-colors duration-fast",
                    windowDays === days
                      ? "bg-secondary text-foreground-strong shadow-rim"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {days}d
                </button>
              ))}
            </div>

            <Button
              type="button"
              variant="outline"
              size="sm"
              data-testid="overview-create-btn"
              onClick={() => onOpenCreate("agent")}
            >
              <Plus className="h-4 w-4" />
              <span>{tr(t, "agents.overview.create_cta", "Create")}</span>
            </Button>
          </div>
        </header>

        <section
          aria-label="Key metrics"
          data-testid="overview-kpi-triad"
          className="grid grid-cols-1 gap-4 md:grid-cols-3"
        >
          <div className="rounded-lg border border-border bg-card p-block shadow-rim">
            <div className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.overview.kpi_sessions", "Sessions")}
            </div>
            <div
              data-testid="kpi-sessions-value"
              className="mt-2 text-2xl font-semibold text-foreground-strong tabular-nums"
            >
              {loading && !overview ? "—" : sessionsTotal}
            </div>
            <p className="mt-1 text-xs text-muted-foreground tabular-nums">
              {fill(tr(t, "agents.overview.kpi_sessions_sub", "{active} active · {agents} agents"), {
                active: activeSessions,
                agents: agentsTotal,
              })}
            </p>
          </div>

          <div className="rounded-lg border border-border bg-card p-block shadow-rim">
            <div className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.overview.kpi_error_rate", "Error rate")}
            </div>
            <div
              data-testid="kpi-error-rate-value"
              className="mt-2 text-2xl font-semibold text-foreground-strong tabular-nums"
            >
              {errorRateDisplay}
            </div>
            <p className="mt-1 text-xs text-muted-foreground tabular-nums">
              {fill(
                tr(t, "agents.overview.kpi_error_rate_sub", "{errors} terminal of {runs} runs"),
                { errors: terminalErrors, runs: totalRuns },
              )}
            </p>
          </div>

          <div className="rounded-lg border border-border bg-card p-block shadow-rim">
            <div className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.overview.kpi_spend", "Spend & active time")}
            </div>
            <div
              data-testid="kpi-spend-value"
              className="mt-2 text-2xl font-semibold text-foreground-strong tabular-nums"
            >
              {loading && !overview ? "—" : `${spendDisplay} · ${activeTimeDisplay}`}
            </div>
            <p className="mt-1 text-xs text-muted-foreground tabular-nums">
              {fill(
                tr(t, "agents.overview.kpi_spend_sub", "{duration} active · {approvals} pending"),
                { duration: activeTimeDisplay, approvals: pendingApprovals },
              )}
            </p>
          </div>
        </section>

        {/* Open-canvas chart directly on --background (zero outer wrapper card). */}
        <section aria-label="Daily sessions" className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-foreground-strong">
              {fill(tr(t, "agents.overview.chart_title", "Daily sessions ({days}d)"), {
                days: overview?.window_days ?? windowDays,
              })}
            </h2>
            <div className="flex items-center gap-4 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="h-2 w-2 rounded-full bg-accent" />
                <span>{tr(t, "agents.overview.kpi_sessions", "Sessions")}</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="h-2 w-2 rounded-full bg-destructive" />
                <span>{tr(t, "agents.roster.status.error", "Error")}</span>
              </span>
            </div>
          </div>

          <DailySessionsSvg
            series={overview?.daily_series ?? []}
            emptyLabel={tr(t, "agents.overview.chart_empty", "No sessions recorded in this window.")}
          />
        </section>

        <section aria-label="Capabilities" className="space-y-3">
          <h2 className="text-sm font-semibold text-foreground-strong">
            {tr(t, "agents.overview.capabilities_heading", "Capabilities")}
          </h2>

          <div
            data-testid="overview-capabilities-grid"
            className="grid grid-cols-1 gap-4 md:grid-cols-2"
          >
            <div className="rounded-lg border border-border bg-card p-block shadow-rim">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-foreground-strong">
                  {tr(t, "agents.overview.cap_skills_title", "Skills")}
                </h3>
                <Badge variant="default">
                  {tr(t, "agents.overview.probe_ready", "Ready")}
                </Badge>
              </div>
              <p className="mt-1.5 text-sm text-foreground-secondary">
                {tr(
                  t,
                  "agents.overview.cap_skills_body",
                  "Shared Dodaios skills bound per agent version.",
                )}
              </p>
            </div>

            <div className="rounded-lg border border-border bg-card p-block shadow-rim">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-foreground-strong">
                  {tr(t, "agents.overview.cap_deployments_title", "Deployments")}
                </h3>
                <Badge variant="default">Phase 3</Badge>
              </div>
              <p className="mt-1.5 text-sm text-foreground-secondary">
                {tr(
                  t,
                  "agents.overview.cap_deployments_body",
                  "Routine autonomy defaults to approval required; scheduled triggers arrive in Phase 3.",
                )}
              </p>
            </div>

            <div className="rounded-lg border border-border bg-card p-block shadow-rim">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-foreground-strong">
                  {tr(t, "agents.overview.cap_outcomes_title", "Outcomes")}
                </h3>
                <Badge variant="success">
                  {tr(t, "agents.overview.probe_ready", "Ready")}
                </Badge>
              </div>
              <p className="mt-1.5 text-sm text-foreground-secondary">
                {tr(
                  t,
                  "agents.overview.cap_outcomes_body",
                  "Append-only session event logs and spend metering active.",
                )}
              </p>
            </div>

            <div className="rounded-lg border border-border bg-card p-block shadow-rim">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-foreground-strong">
                  {tr(t, "agents.overview.cap_environments_title", "Environments")}
                </h3>
                <Badge variant={probes?.local_workspace.available !== false ? "success" : "warning"}>
                  {probes?.local_workspace.available !== false
                    ? tr(t, "agents.overview.probe_ready", "Ready")
                    : tr(t, "agents.overview.probe_unavailable", "Unavailable")}
                </Badge>
              </div>
              <p className="mt-1.5 text-sm text-foreground-secondary">
                {tr(
                  t,
                  "agents.overview.cap_environments_body",
                  "Tier A local workspace and Git worktree ready; Tier B container sandbox probed on demand.",
                )}
              </p>

              {probes && (
                <dl className="mt-3 space-y-1.5 border-t border-border pt-3 text-xs">
                  {(
                    [
                      ["Tier A Local", probes.local_workspace],
                      ["Tier B Docker", probes.container_sandbox],
                      ["Tier C SSH", probes.remote_ssh],
                    ] as const
                  ).map(([label, probe]) => (
                    <div key={label} className="flex items-center justify-between gap-2">
                      <dt className="flex items-center gap-1.5 font-medium text-foreground-secondary">
                        <span
                          aria-hidden="true"
                          className={cn(
                            "h-2 w-2 rounded-full",
                            probe.available ? "bg-success" : "bg-foreground-faint",
                          )}
                        />
                        <span>{label}</span>
                      </dt>
                      <dd className="truncate text-muted-foreground">{probe.detail}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
