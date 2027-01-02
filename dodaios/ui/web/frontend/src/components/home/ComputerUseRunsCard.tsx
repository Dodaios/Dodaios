import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, LoaderCircle, Monitor, Square, XCircle } from "lucide-react";

import { FOCUS, PANEL_ICON, PANEL_ROW, PanelSection, ShowMore } from "@/components/home/panelParts";
import { useT } from "@/i18n";
import {
  fetchComputerUseRuns,
  stopComputerUseRun,
  type ComputerUseRun,
} from "@/lib/cuRunsApi";
import { cn } from "@/lib/utils";

/** How many Computer-Use runs show before the rest folds away. */
export const CU_RUNS_SHOWN = 4;
const CU_RUNS_LIMIT = 12;

function isActiveStatus(status: string): boolean {
  return status === "running" || status === "queued";
}

function statusLabelKey(status: string): string {
  switch (status) {
    case "queued":
      return "sidebar.cu_run_status_queued";
    case "running":
      return "sidebar.cu_run_status_running";
    case "finished":
      return "sidebar.cu_run_status_finished";
    case "cancelled":
      return "sidebar.cu_run_status_cancelled";
    case "timeout":
      return "sidebar.cu_run_status_timeout";
    default:
      return "sidebar.cu_run_status_error";
  }
}

function StatusGlyph({ status }: { status: string }) {
  if (isActiveStatus(status)) {
    return (
      <LoaderCircle
        aria-hidden
        strokeWidth={1.75}
        className="h-3.5 w-3.5 shrink-0 text-success motion-safe:animate-spin"
      />
    );
  }
  if (status === "finished") {
    return <CheckCircle2 aria-hidden strokeWidth={1.75} className="h-3.5 w-3.5 shrink-0 text-success" />;
  }
  if (status === "cancelled") {
    return <XCircle aria-hidden strokeWidth={1.75} className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />;
  }
  return <AlertCircle aria-hidden strokeWidth={1.75} className="h-3.5 w-3.5 shrink-0 text-destructive" />;
}

/**
 * Compact card on Home Activity listing active and recent Computer-Use runs,
 * with an individual Stop control for every running or queued job.
 *
 * Stays hidden when there are no runs so Home Activity remains calm until
 * desktop automation runs.
 */
export function ComputerUseRunsCard({
  alwaysShow = false,
}: {
  /** Render the section container even when the run list is empty. */
  alwaysShow?: boolean;
} = {}) {
  const t = useT();
  const queryClient = useQueryClient();
  const [expanded, setExpanded] = useState(false);
  const [stoppingIds, setStoppingIds] = useState<ReadonlySet<string>>(() => new Set());

  const query = useQuery({
    queryKey: ["home", "cu-runs"],
    queryFn: () => fetchComputerUseRuns(CU_RUNS_LIMIT),
    staleTime: 3_000,
    refetchInterval: (q) => {
      if (import.meta.env.MODE === "test") return false;
      const active = q.state.data?.active ?? 0;
      return active > 0 ? 3_000 : 15_000;
    },
    retry: false,
  });

  const stopMutation = useMutation({
    mutationFn: (runId: string) => stopComputerUseRun(runId),
    onMutate: (runId) => {
      setStoppingIds((prev) => new Set(prev).add(runId));
    },
    onSettled: (_data, _err, runId) => {
      setStoppingIds((prev) => {
        const next = new Set(prev);
        next.delete(runId);
        return next;
      });
      void queryClient.invalidateQueries({ queryKey: ["home", "cu-runs"] });
    },
  });

  const runs: ComputerUseRun[] = query.data?.runs ?? [];
  if (runs.length === 0 && !alwaysShow) {
    return null;
  }

  const shown = expanded ? runs : runs.slice(0, CU_RUNS_SHOWN);

  return (
    <div data-testid="computer-use-runs-card">
      <PanelSection id="cu-runs" title={t("sidebar.cu_runs")}>
        {shown.map((run) => {
          const active = run.stoppable || isActiveStatus(run.status);
          const stopping = stoppingIds.has(run.run_id);
          const statusLabel = t(statusLabelKey(run.status));
          return (
            <div
              key={run.run_id}
              data-testid={`cu-run-${run.run_id}`}
              data-status={run.status}
              className={cn(PANEL_ROW, "justify-between")}
            >
              <Monitor aria-hidden strokeWidth={1.75} className={PANEL_ICON} />
              <div className="min-w-0 flex-1">
                <p title={run.goal} className="truncate text-sm text-foreground">
                  {run.goal}
                </p>
                <p className="flex items-center gap-1 text-xs text-muted-foreground">
                  <StatusGlyph status={run.status} />
                  <span data-testid={`cu-run-status-${run.run_id}`}>{statusLabel}</span>
                </p>
              </div>
              {active && (
                <button
                  type="button"
                  data-testid={`cu-run-stop-${run.run_id}`}
                  disabled={stopping}
                  aria-label={`${t("sidebar.cu_run_stop")}: ${run.goal}`}
                  onClick={() => stopMutation.mutate(run.run_id)}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-1 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-0.5 text-xs font-medium text-destructive transition-colors hover:bg-destructive/20 disabled:opacity-50",
                    FOCUS,
                  )}
                >
                  <Square aria-hidden className="h-2.5 w-2.5 fill-current" />
                  {stopping ? t("sidebar.cu_run_stopping") : t("sidebar.cu_run_stop")}
                </button>
              )}
            </div>
          );
        })}
        {runs.length > CU_RUNS_SHOWN && (
          <ShowMore
            testId="cu-runs-more"
            open={expanded}
            onToggle={() => setExpanded((value) => !value)}
          />
        )}
      </PanelSection>
    </div>
  );
}
